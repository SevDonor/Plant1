/**
 * ============================================================================
 * A.PLANT — STANDALONE DUAL OLED STREAMING TEST FIRMWARE (ESP32 30-PIN)
 * ============================================================================
 * Board: ESP32 DevKit v1 (30-pin, ESP32-WROOM-32)
 * Hardware: 2x Monochrome OLED 128x64 (SSD1309 / SSD1306) sharing SAME I2C addr 0x3C
 *
 * 4-PIN DUAL I2C WIRING (2 independent hardware I2C buses):
 *   - OLED TRAI (Bus 0 - Wire,  0x3C): SDA = GPIO 21, SCL = GPIO 22
 *   - OLED PHAI (Bus 1 - Wire1, 0x3C): SDA = GPIO 25, SCL = GPIO 26
 *   - VCC = 3.3V, GND = GND (chung cho ca 2 man hinh)
 *
 * Serial Protocol (460800 baud, newline '\n' terminated):
 *   PING                 -> PONG:{"oled_l":true,"oled_r":true,...}
 *   OLED_PAIR:<base64>   -> 2048 bytes (1024B Left + 1024B Right), flush ca 2 man
 *   OLED_L:<base64>      -> 1024 bytes, flush man Trai
 *   OLED_R:<base64>      -> 1024 bytes, flush man Phai
 *   CLEAR                -> Tat den ca 2 man (0x00)
 *   TEST                 -> Ve khung vien + dau L/R de kiem tra chieu & day noi
 *   CONTRAST:<0..255>    -> Chinh do sang 2 man hinh
 *   INVERT:<0|1>         -> Dao mau trang/den
 * ============================================================================
 */

#include <Arduino.h>
#include <Wire.h>
#include <stdint.h>
#include <string.h>

#ifndef OLED_L_SDA
#define OLED_L_SDA 21
#endif
#ifndef OLED_L_SCL
#define OLED_L_SCL 22
#endif
#ifndef OLED_R_SDA
#define OLED_R_SDA 25
#endif
#ifndef OLED_R_SCL
#define OLED_R_SCL 26
#endif
#ifndef OLED_I2C_ADDR
#define OLED_I2C_ADDR 0x3C
#endif
#ifndef OLED_I2C_FREQ
#define OLED_I2C_FREQ 400000
#endif

static uint8_t addrL = OLED_I2C_ADDR;
static uint8_t addrR = OLED_I2C_ADDR;
static bool hasOledL = false;
static bool hasOledR = false;

static uint8_t bufL[1024];
static uint8_t bufR[1024];
static uint8_t decodeTmp[2048];

// 2048 bytes Base64 = 2732 chars + prefix "OLED_PAIR:" (10) -> 3200 bytes buffer is plenty
static constexpr size_t RX_BUF_SIZE = 3200;
static char rxBuf[RX_BUF_SIZE];
static size_t rxLen = 0;

// ============================================================================
// SSD1309 / SSD1306 MINIMAL I2C DRIVER (128x64, 1024 bytes)
// ============================================================================
static bool i2cProbe(TwoWire& bus, uint8_t addr) {
    bus.beginTransmission(addr);
    return bus.endTransmission() == 0;
}

static void oledCmd(TwoWire& bus, uint8_t addr, uint8_t cmd) {
    bus.beginTransmission(addr);
    bus.write(0x00);
    bus.write(cmd);
    bus.endTransmission();
}

static void oledInit(TwoWire& bus, uint8_t addr) {
    static const uint8_t initSeq[] = {
        0xAE,       // Display OFF
        0xD5, 0x80, // Clock divide
        0xA8, 0x3F, // Multiplex 1/64
        0xD3, 0x00, // Display offset 0
        0x40,       // Start line 0
        0x8D, 0x14, // Charge pump ON (SSD1306; ignored by SSD1309)
        0x20, 0x00, // Horizontal addressing mode
        0xA1,       // Segment remap
        0xC8,       // COM scan dec
        0xDA, 0x12, // COM pins
        0x81, 0xCF, // Contrast
        0xD9, 0xF1, // Pre-charge
        0xDB, 0x40, // VCOMH deselect
        0xA4,       // Entire display ON (resume RAM)
        0xA6,       // Normal display (not inverted)
        0xAF        // Display ON
    };
    for (uint8_t c : initSeq) {
        oledCmd(bus, addr, c);
    }
}

static void oledFlush(TwoWire& bus, uint8_t addr, const uint8_t* buf) {
    oledCmd(bus, addr, 0x21); oledCmd(bus, addr, 0); oledCmd(bus, addr, 127);
    oledCmd(bus, addr, 0x22); oledCmd(bus, addr, 0); oledCmd(bus, addr, 7);
    // ESP32 Wire TX buffer is 128 bytes -> send 32 bytes/chunk safely
    for (int i = 0; i < 1024; i += 32) {
        bus.beginTransmission(addr);
        bus.write(0x40);
        bus.write(&buf[i], 32);
        bus.endTransmission();
    }
}

static inline void setPixelPhys(uint8_t* buf, int px, int py, bool on) {
    if (px < 0 || px >= 128 || py < 0 || py >= 64) return;
    int idx = px + (py >> 3) * 128;
    if (on) buf[idx] |= (1u << (py & 7));
    else buf[idx] &= ~(1u << (py & 7));
}

// Draw logical 64x128 portrait pixel into rotated physical 128x64 buffer
static inline void setPixelPortrait(uint8_t* buf, int x, int y, bool isLeft, bool on) {
    if (x < 0 || x >= 64 || y < 0 || y >= 128) return;
    int px = isLeft ? y : (127 - y);
    int py = isLeft ? (63 - x) : x;
    setPixelPhys(buf, px, py, on);
}

static void drawBootEye(uint8_t* buf, bool isLeft) {
    memset(buf, 0, 1024);
    // Built-in Large Aura Normal oval (49x74 centered at 32, 64)
    float cx = 32.0f, cy = 64.0f, rx = 24.5f, ry = 37.0f;
    for (int y = 26; y <= 102; y++) {
        for (int x = 7; x <= 57; x++) {
            float dx = (x - cx) / rx;
            float dy = (y - cy) / ry;
            if (dx * dx + dy * dy <= 1.0f) {
                setPixelPortrait(buf, x, y, isLeft, true);
            }
        }
    }
}

static void drawAlignmentTest(uint8_t* buf, bool isLeft) {
    memset(buf, 0, 1024);
    // Outer 1px border (64x128 portrait)
    for (int x = 0; x < 64; x++) {
        setPixelPortrait(buf, x, 0, isLeft, true);
        setPixelPortrait(buf, x, 127, isLeft, true);
    }
    for (int y = 0; y < 128; y++) {
        setPixelPortrait(buf, 0, y, isLeft, true);
        setPixelPortrait(buf, 63, y, isLeft, true);
    }
    // Top marker bar (shows TOP edge in portrait orientation)
    for (int y = 4; y < 10; y++) {
        for (int x = 12; x < 52; x++) {
            setPixelPortrait(buf, x, y, isLeft, true);
        }
    }
    // Center big "L" or "R" glyph (approx 24x36)
    if (isLeft) {
        for (int y = 46; y < 82; y++)
            for (int x = 20; x < 26; x++) setPixelPortrait(buf, x, y, true, true);
        for (int y = 76; y < 82; y++)
            for (int x = 20; x < 44; x++) setPixelPortrait(buf, x, y, true, true);
    } else {
        for (int y = 46; y < 82; y++)
            for (int x = 20; x < 26; x++) setPixelPortrait(buf, x, y, false, true);
        for (int y = 46; y < 52; y++)
            for (int x = 20; x < 42; x++) setPixelPortrait(buf, x, y, false, true);
        for (int y = 61; y < 67; y++)
            for (int x = 20; x < 42; x++) setPixelPortrait(buf, x, y, false, true);
        for (int y = 46; y < 67; y++)
            for (int x = 36; x < 42; x++) setPixelPortrait(buf, x, y, false, true);
        for (int i = 0; i < 16; i++)
            for (int t = 0; t < 6; t++) setPixelPortrait(buf, 26 + i + t / 2, 66 + i, false, true);
    }
}

// ============================================================================
// FAST BASE64 DECODER
// ============================================================================
static int8_t b64Val(char c) {
    if (c >= 'A' && c <= 'Z') return c - 'A';
    if (c >= 'a' && c <= 'z') return c - 'a' + 26;
    if (c >= '0' && c <= '9') return c - '0' + 52;
    if (c == '+') return 62;
    if (c == '/') return 63;
    return -1;
}

static size_t base64Decode(const char* src, size_t srcLen, uint8_t* dst, size_t dstMax) {
    size_t out = 0;
    uint32_t acc = 0;
    int bits = 0;
    for (size_t i = 0; i < srcLen; i++) {
        char c = src[i];
        if (c == '=') break;
        int8_t v = b64Val(c);
        if (v < 0) continue;
        acc = (acc << 6) | (uint32_t)v;
        bits += 6;
        if (bits >= 8) {
            bits -= 8;
            if (out < dstMax) dst[out++] = (uint8_t)((acc >> bits) & 0xFF);
        }
    }
    return out;
}

// ============================================================================
// COMMAND HANDLER
// ============================================================================
static void sendStatus() {
    Serial.printf(
        "PONG:{\"oled_l\":%s,\"oled_r\":%s,\"addr_l\":\"0x%02X\",\"addr_r\":\"0x%02X\","
        "\"pins\":{\"l\":[%d,%d],\"r\":[%d,%d]}}\n",
        hasOledL ? "true" : "false",
        hasOledR ? "true" : "false",
        addrL, addrR,
        OLED_L_SDA, OLED_L_SCL,
        OLED_R_SDA, OLED_R_SCL
    );
}

static void handleLine(const char* line, size_t len) {
    if (len == 0) return;

    if (strcmp(line, "PING") == 0) {
        sendStatus();
    } else if (strncmp(line, "OLED_PAIR:", 10) == 0) {
        size_t n = base64Decode(line + 10, len - 10, decodeTmp, sizeof(decodeTmp));
        if (n == 2048) {
            memcpy(bufL, decodeTmp, 1024);
            memcpy(bufR, decodeTmp + 1024, 1024);
            if (hasOledL) oledFlush(Wire, addrL, bufL);
            if (hasOledR) oledFlush(Wire1, addrR, bufR);
            Serial.println("OK:PAIR");
        } else {
            Serial.printf("ERR:PAIR_LEN_%u\n", (unsigned)n);
        }
    } else if (strncmp(line, "OLED_L:", 7) == 0) {
        size_t n = base64Decode(line + 7, len - 7, decodeTmp, 1024);
        if (n == 1024) {
            memcpy(bufL, decodeTmp, 1024);
            if (hasOledL) oledFlush(Wire, addrL, bufL);
            Serial.println("OK:L");
        } else {
            Serial.printf("ERR:L_LEN_%u\n", (unsigned)n);
        }
    } else if (strncmp(line, "OLED_R:", 7) == 0) {
        size_t n = base64Decode(line + 7, len - 7, decodeTmp, 1024);
        if (n == 1024) {
            memcpy(bufR, decodeTmp, 1024);
            if (hasOledR) oledFlush(Wire1, addrR, bufR);
            Serial.println("OK:R");
        } else {
            Serial.printf("ERR:R_LEN_%u\n", (unsigned)n);
        }
    } else if (strcmp(line, "CLEAR") == 0) {
        memset(bufL, 0, 1024);
        memset(bufR, 0, 1024);
        if (hasOledL) oledFlush(Wire, addrL, bufL);
        if (hasOledR) oledFlush(Wire1, addrR, bufR);
        Serial.println("OK:CLEAR");
    } else if (strcmp(line, "TEST") == 0) {
        drawAlignmentTest(bufL, true);
        drawAlignmentTest(bufR, false);
        if (hasOledL) oledFlush(Wire, addrL, bufL);
        if (hasOledR) oledFlush(Wire1, addrR, bufR);
        Serial.println("OK:TEST");
    } else if (strncmp(line, "CONTRAST:", 9) == 0) {
        int v = constrain(atoi(line + 9), 0, 255);
        if (hasOledL) { oledCmd(Wire, addrL, 0x81); oledCmd(Wire, addrL, (uint8_t)v); }
        if (hasOledR) { oledCmd(Wire1, addrR, 0x81); oledCmd(Wire1, addrR, (uint8_t)v); }
        Serial.printf("OK:CONTRAST:%d\n", v);
    } else if (strncmp(line, "INVERT:", 7) == 0) {
        bool inv = (atoi(line + 7) != 0);
        uint8_t cmd = inv ? 0xA7 : 0xA6;
        if (hasOledL) oledCmd(Wire, addrL, cmd);
        if (hasOledR) oledCmd(Wire1, addrR, cmd);
        Serial.printf("OK:INVERT:%d\n", inv ? 1 : 0);
    } else {
        Serial.println("ERR:UNKNOWN_CMD");
    }
}

void setup() {
    Serial.setRxBufferSize(4096);
    Serial.begin(460800);
    delay(150);

    // 2 independent hardware I2C buses -> 4 pins total, both screens can share 0x3C
    Wire.begin(OLED_L_SDA, OLED_L_SCL, OLED_I2C_FREQ);
    Wire.setTimeOut(50);
    Wire1.begin(OLED_R_SDA, OLED_R_SCL, OLED_I2C_FREQ);
    Wire1.setTimeOut(50);

    if (i2cProbe(Wire, 0x3C)) { addrL = 0x3C; hasOledL = true; }
    else if (i2cProbe(Wire, 0x3D)) { addrL = 0x3D; hasOledL = true; }

    if (i2cProbe(Wire1, 0x3C)) { addrR = 0x3C; hasOledR = true; }
    else if (i2cProbe(Wire1, 0x3D)) { addrR = 0x3D; hasOledR = true; }

    if (hasOledL) {
        oledInit(Wire, addrL);
        drawBootEye(bufL, true);
        oledFlush(Wire, addrL, bufL);
    }
    if (hasOledR) {
        oledInit(Wire1, addrR);
        drawBootEye(bufR, false);
        oledFlush(Wire1, addrR, bufR);
    }

    sendStatus();
}

void loop() {
    while (Serial.available()) {
        char c = (char)Serial.read();
        if (c == '\r') continue;
        if (c == '\n') {
            rxBuf[rxLen] = '\0';
            handleLine(rxBuf, rxLen);
            rxLen = 0;
        } else if (rxLen < RX_BUF_SIZE - 1) {
            rxBuf[rxLen++] = c;
        } else {
            // Overflow guard: reset line
            rxLen = 0;
        }
    }
}
