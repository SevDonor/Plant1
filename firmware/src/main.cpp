/**
 * ============================================================================
 * A.PLANT — UNIFIED FULL ESP32-S3 FIRMWARE (v2.2 · USB Serial + Wi-Fi Hotspot TCP)
 * ============================================================================
 * Board muc tieu: ESP32-S3-WROOM-1-N16R8 DevKitC-1 (16MB Flash + 8MB OPI PSRAM)
 * Giao tiep: Song song USB Serial 115200 baud va Wi-Fi STA TCP Client (:9000).
 * Tuong thich nguoc 100% voi Backend Prototype, Desktop App v2 & Firmware Test UI.
 *
 * So do chan (an toan Wi-Fi & Octal PSRAM, xem include/pin_config.h & platformio.ini):
 *   Hang ben TRAI:
 *     - Micro INMP441 (I2S_0 RX)   : WS=4, SCK=5, SD=6 (L/R -> GND)
 *     - Loa MAX98357A (I2S_1 TX)   : LRCLK=15, BCLK=16, DIN=17, SD=18 (SD=LOW mac dinh)
 *     - Bus I2C 0 (Wire, 400kHz)   : SDA=11, SCL=12 -> OLED1 + MPU6050 + AHT20/BMP280 + BH1750
 *     - MPU6050 INT                : GPIO 10
 *
 *   Hang ben PHAI:
 *     - Do am dat (ADC1_CH0)       : GPIO 1  (an toan 100% khi bat Wi-Fi)
 *     - Bus I2C 1 (Wire1, 400kHz)  : SDA=41, SCL=42 -> OLED2 (ho tro auto-probe 2 bus)
 *     - Muc nuoc XKC-Y25 (Digital) : GPIO 38 (chia ap 5V->3.3V neu OUT la 5V)
 *     - Bom mini 5V (PC817+MOSFET) : GPIO 47 (Digital/PWM, sach, khong glitch boot)
 *     - LED trang thai             : GPIO 21
 * ============================================================================
 */

#include <Arduino.h>
#include <Preferences.h>
#include <WiFi.h>
#include <Wire.h>
#include <driver/i2s.h>
#include <esp_heap_caps.h>
#include <math.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "pin_config.h"

static constexpr const char* FW_VERSION = "APLANT_UNIFIED_v2.2";

// ============================================================================
// 1. ERROR BITMASK & CONSTANTS
// ============================================================================
static constexpr uint16_t ERR_MPU_FAULT   = 0x0001;
static constexpr uint16_t ERR_AHT_FAULT   = 0x0002;
static constexpr uint16_t ERR_BMP_FAULT   = 0x0004;
static constexpr uint16_t ERR_BH_FAULT    = 0x0008;
static constexpr uint16_t ERR_OLED1_FAULT = 0x0010;
static constexpr uint16_t ERR_OLED2_FAULT = 0x0020;
static constexpr uint16_t ERR_MIC_FAULT   = 0x0040;
static constexpr uint16_t ERR_TANK_EMPTY  = 0x0100;
static constexpr uint16_t ERR_WATER_FAULT = 0x0200;
static constexpr uint16_t ERR_OVERWATER   = 0x0400;

static constexpr size_t RX_BUF_SIZE = 4096;
static char   gSerialRxBuf[RX_BUF_SIZE];
static size_t gSerialRxLen = 0;
static char   gTcpRxBuf[RX_BUF_SIZE];
static size_t gTcpRxLen = 0;

static Preferences gPrefs;
static uint32_t gTelIntervalMs = 500;
static uint16_t gErrCodes      = 0;

// LED mode: 0=OFF, 1=ON, 2=AUTO (heartbeat)
static uint8_t gLedMode = 2;

// ============================================================================
// 1B. WI-FI STA + TCP HOTSPOT CLIENT (:9000)
// ============================================================================
static bool       gWifiEnabled     = true;
static String     gWifiSsid        = DEFAULT_WIFI_SSID;
static String     gWifiPass        = DEFAULT_WIFI_PASS;
static String     gTcpHost         = DEFAULT_TCP_HOST; // "" or "AUTO" = WiFi.gatewayIP()
static uint16_t   gTcpPort         = DEFAULT_TCP_PORT;
static WiFiClient gTcpClient;
static bool       gWifiConnected   = false;
static uint32_t   gLastWifiRetryMs = 0;
static uint32_t   gLastTcpRetryMs  = 0;

// ============================================================================
// 2. HARDWARE PRESENCE & AUTO-DETECTED I2C BUS POINTERS
// ============================================================================
static bool     hasMpu    = false;
static uint8_t  mpuAddr   = 0x68;
static TwoWire* mpuBus    = &Wire;

static bool     hasOled1  = false;
static uint8_t  oled1Addr = 0x3C;

static bool     hasOled2  = false;
static uint8_t  oled2Addr = 0x3C;

static bool     hasAht20  = false;
static TwoWire* ahtBus    = &Wire;

static bool     hasBmp280 = false;
static uint8_t  bmpAddr   = 0x76;
static TwoWire* bmpBus    = &Wire;

static bool     hasBh1750 = false;
static uint8_t  bhAddr    = 0x23;
static TwoWire* bhBus     = &Wire;

static bool     hasMic    = false;
static bool     hasSpkI2s = false;

static inline int busIdOf(const TwoWire* bus) {
    return (bus == &Wire1) ? 1 : 0;
}

// ============================================================================
// 3. SENSOR STATES
// ============================================================================
// BMP280 calibration
static uint16_t bmp_T1 = 27504;
static int16_t  bmp_T2 = 26435, bmp_T3 = -1000;
static uint16_t bmp_P1 = 36477;
static int16_t  bmp_P2 = -10685, bmp_P3 = 3024, bmp_P4 = 2855, bmp_P5 = 140;
static int16_t  bmp_P6 = -7, bmp_P7 = 15500, bmp_P8 = -14600, bmp_P9 = 6000;

// Soil ADC Moving Average 16 (ADC1_CH0 on GPIO 1 — 100% Wi-Fi Safe)
static constexpr int SOIL_DEFAULT_DRY_ADC = 3200;
static constexpr int SOIL_DEFAULT_WET_ADC = 1100;
static constexpr int SOIL_MIN_SPAN_ADC    = 100;
static int     soilDryAdc = SOIL_DEFAULT_DRY_ADC;
static int     soilWetAdc = SOIL_DEFAULT_WET_ADC;
static int     soilDryMv  = (SOIL_DEFAULT_DRY_ADC * 3300) / 4095;
static int     soilWetMv  = (SOIL_DEFAULT_WET_ADC * 3300) / 4095;
static int     soilBuf[16];
static int     soilMvBuf[16];
static uint8_t soilIdx    = 0;
static bool    soilFilled = false;
static bool    soilDryEventSent = false;

// XKC-Y25 debounce (GPIO 38)
static bool     xkcActiveLow    = true;
static bool     xkcPullup       = false;
static uint32_t xkcDebounceMs   = 150;
static int      xkcCandidate    = HIGH;
static int      xkcStable       = HIGH;
static uint32_t xkcCandidateMs  = 0;

// Environment telemetry
static float gSoilPct   = 55.0f;
static int   gSoilAdc   = 2000;
static int   gSoilMv    = 1600;
static float gTempC     = 27.0f;
static float gBmpTempC  = 27.0f;
static float gAirHum    = 60.0f;
static float gLux       = 350.0f;
static float gPressHpa  = 1013.2f;
static float gAltitudeM = 0.0f;
static bool  gTankOk    = true;

// Non-blocking AHT20
static bool     ahtPending   = false;
static uint32_t ahtTriggerMs = 0;

// MPU6050 state
static float    gAx = 0.0f, gAy = 0.0f, gAz = 1.0f;
static float    gGx = 0.0f, gGy = 0.0f, gGz = 0.0f;
static float    gRoll = 0.0f, gPitch = 0.0f, gYaw = 0.0f, gTilt = 0.0f, gDynG = 0.0f;
static float    gxBias = 0.0f, gyBias = 0.0f, gzBias = 0.0f;
static float    rollOffset = 0.0f, pitchOffset = 0.0f;
static uint32_t lastMpuMs    = 0;
static uint32_t lastTapMs    = 0;
static uint32_t lastShakeMs  = 0;
static bool     gTiltCritical = false;
static bool     mpuAngleSeeded  = false;
static uint8_t  mpuBadFrames    = 0;
static uint32_t lastMpuReinitMs = 0;

// ============================================================================
// 5. PUMP & WATERING STATE MACHINE (GPIO 47)
// ============================================================================
enum PumpMode  : uint8_t { PMODE_AUTO = 0, PMODE_MANUAL = 1, PMODE_PROTECT = 2 };
enum PumpPhase : uint8_t { PUMP_IDLE = 0, PUMP_RUNNING_3S = 1, PUMP_SOAKING_2S = 2, PUMP_MEASURING = 3, PUMP_DIRECT = 4 };

static PumpMode  pumpMode          = PMODE_AUTO;
static PumpPhase pumpPhase         = PUMP_IDLE;
static bool      pumpHwOn          = false;
static bool      pumpActiveHigh    = true;
static uint8_t   pumpPwmPct        = 100;
static bool      pumpPwmAttached   = false;
static uint32_t  pumpPulseDurMs    = 3000;
static uint32_t  pumpSoakDurMs     = 2000;
static uint32_t  pumpMeasureDurMs  = 1000;
static uint32_t  pumpMaxRunSec     = 30;
static uint8_t   pumpMaxCycles     = 5;
static uint32_t  pumpPhaseStartMs  = 0;
static uint32_t  pumpOnSinceMs     = 0;
static uint32_t  pumpDirectEndMs   = 0; // 0 = indefinite (capped by pumpMaxRunSec)
static int       thresholdPct      = 35;
static uint8_t   consecutiveCycles = 0;
static uint16_t  dailyCycles       = 0;
static float     preWaterSoilPct   = 0.0f;

static constexpr uint32_t PUMP_PWM_FREQ_HZ = 500;
static constexpr uint8_t  PUMP_PWM_RES     = 8;
static constexpr uint8_t  PUMP_PWM_CH      = 0;

// ============================================================================
// 6. DUAL OLED STATE (AUTO EYES + STREAM FRAMEBUFFER + ISLAND SYNC)
// ============================================================================
static uint8_t oledBuf1[1024];
static uint8_t oledBuf2[1024];
static uint8_t b64DecodeTmp[2048];

static bool     gOledStreamMode  = false; // false=AUTO built-in eyes, true=external framebuffer stream
static bool     gOledPower       = true;
static bool     gOledHwPowered   = true;
static uint8_t  gOledContrast    = 0xCF;
static bool     gOledInvert      = false;
static bool     gOledFlip1       = false;
static bool     gOledFlip2       = false;
static bool     gIslandSync      = false;
static String   gEmotion         = "HAPPY";
static String   gEmoOverride     = "";
static bool     gSleeping        = false;
static bool     gAutoDarkSleep   = true;
static float    gDarkLuxThr      = 10.0f;
static uint8_t  gWakeSens        = 60; // 10..100
static uint32_t gWakeAnimUntilMs = 0;
static uint32_t gTapAnimUntilMs  = 0;
static uint32_t gDarkSinceMs     = 0;
static int      gLipLevel        = 0;
static uint32_t lastLipMs        = 0;
static uint32_t lastBlinkMs      = 0;
static bool     isBlinking       = false;
static uint32_t blinkStartMs     = 0;

// ============================================================================
// 7. MICROPHONE INMP441 (I2S_NUM_0 RX)
// ============================================================================
static constexpr uint32_t MIC_SAMPLE_RATE = 16000;
static constexpr size_t   MIC_PSRAM_MAX   = 96000; // 6.0s if PSRAM available
static constexpr size_t   MIC_SRAM_MAX    = 64000; // 4.0s internal RAM fallback
static constexpr size_t   MIC_PREROLL_LEN = 4800;  // 300ms pre-roll

enum MicRecState : uint8_t { MIC_IDLE = 0, MIC_VAD_REC = 1, MIC_FIXED_REC = 2 };

static bool        gMicStream      = false; // Auto-VAD -> PCM_START/B64/END
static bool        gMicRawStream   = false; // Continuous AUD:<b64>
static bool        gMicWaveStream  = false; // 20Hz MIC_WAVE:{...}
static uint8_t     gMicChanMode    = 0;     // 0=AUTO, 1=LEFT, 2=RIGHT
static float       gMicGain        = 3.0f;
static float       gMicVadThr      = 8.0f;
static float       gMicDcOffset    = 0.0f;
static int         gMicRms         = 0;
static int         gMicPeak        = 0;
static float       gMicDbfs        = -90.0f;
static bool        gMicVadNow      = false;
static int8_t      gMicWave64[64]  = {0};
static int16_t*    gRecBuf         = nullptr;
static size_t      gRecCapacity    = 0;
static size_t      gRecLen         = 0;
static size_t      gRecTarget      = 0;
static MicRecState gMicRecState    = MIC_IDLE;
static uint32_t    gVadSilenceSamp = 0;
static int16_t     gPrerollBuf[MIC_PREROLL_LEN];
static size_t      gPrerollWrite   = 0;
static bool        gPrerollFull    = false;

// ============================================================================
// 8. SPEAKER MAX98357A (I2S_NUM_1 TX — PSRAM RING BUFFER + FREERTOS TASK)
// ============================================================================
enum SpkSdMode  : uint8_t { SPK_SD_LOW = 0, SPK_SD_HIGH = 1, SPK_SD_FLOAT = 2 };
enum SpkOutChan : uint8_t { SPK_CH_BOTH = 0, SPK_CH_LEFT = 1, SPK_CH_RIGHT = 2 };

static constexpr size_t SPK_RING_PSRAM_SAMPLES = 131072; // 256 KB in PSRAM (~8.2s @ 16kHz)
static constexpr size_t SPK_RING_SRAM_SAMPLES  = 16384;  // 32 KB SRAM fallback (~1.0s @ 16kHz)

static SpkSdMode   gSpkSdMode      = SPK_SD_LOW; // Safe mute by default
static SpkOutChan  gSpkOutChan     = SPK_CH_BOTH;
static int         gSpkLrclkPin    = SPK_LRCLK_PIN;
static int         gSpkBclkPin     = SPK_BCLK_PIN;
static int         gSpkDinPin      = SPK_DIN_PIN;
static int         gSpkSdPin       = SPK_SD_PIN;
static uint32_t    gSpkRate        = 16000;
static uint8_t     gSpkVol         = 60; // 0..100
static uint16_t    gSpkPrebufMs    = 120; // Jitter guard pre-buffer (50..500 ms)
static volatile bool gSpkToneActive = false;
static float       gSpkToneFreq    = 880.0f;
static float       gSpkTonePhase   = 0.0f;
static uint8_t     gSpkToneVol     = 60;
static uint32_t    gSpkToneEndMs   = 0;

static int16_t*          gSpkRingBuf      = nullptr;
static size_t            gSpkRingCap      = 0; // power of 2
static volatile size_t   gSpkRingHead     = 0;
static volatile size_t   gSpkRingTail     = 0;
static volatile bool     gSpkPcmPrimed    = false;
static volatile uint32_t gSpkFirstPushMs  = 0;
static volatile bool     gSpkBusy         = false;
static SemaphoreHandle_t gSpkMutex        = nullptr;
static TaskHandle_t      gSpkTaskHandle   = nullptr;

// ============================================================================
// HELPERS: DUAL-TRANSPORT TX (USB + TCP), EVENTS, JSON ESCAPE, BASE64
// ============================================================================
static const char B64_TBL[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

static void txWrite(const char* data, size_t len) {
    if (!data || len == 0) return;
    Serial.write(reinterpret_cast<const uint8_t*>(data), len);
    if (gTcpClient.connected()) {
        gTcpClient.write(reinterpret_cast<const uint8_t*>(data), len);
    }
}

static void txPrintln(const char* s) {
    if (!s) return;
    size_t len = strlen(s);
    String line;
    line.reserve(len + 2);
    line += s;
    line += '\n';
    txWrite(line.c_str(), line.length());
}

static void txPrintln(const String& s) {
    String line;
    line.reserve(s.length() + 2);
    line += s;
    line += '\n';
    txWrite(line.c_str(), line.length());
}

static void txPrintf(const char* fmt, ...) {
    static char txFmtBuf[1600];
    va_list args;
    va_start(args, fmt);
    int n = vsnprintf(txFmtBuf, sizeof(txFmtBuf), fmt, args);
    va_end(args);
    if (n > 0) {
        size_t len = (size_t)min(n, (int)(sizeof(txFmtBuf) - 1));
        txWrite(txFmtBuf, len);
    }
}

static String jsonEscape(const String& s) {
    String out;
    out.reserve(s.length() + 8);
    for (size_t i = 0; i < s.length(); i++) {
        char c = s[i];
        if (c == '"' || c == '\\') { out += '\\'; out += c; }
        else if (c == '\n') out += "\\n";
        else if (c == '\r') out += "\\r";
        else if (static_cast<uint8_t>(c) >= 0x20) out += c;
    }
    return out;
}

static void emitEvent(const char* name, const char* detail) {
    txPrintf("EVT:{\"event\":\"%s\",\"detail\":\"%s\"}\n", name, detail);
}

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

static void sendBase64AudioChunk(const int16_t* pcm, size_t nSamples) {
    const uint8_t* data = reinterpret_cast<const uint8_t*>(pcm);
    size_t len = nSamples * 2;
    String out;
    out.reserve(((len + 2) / 3) * 4 + 6);
    out += "AUD:";
    for (size_t i = 0; i < len; i += 3) {
        uint32_t b = ((uint32_t)data[i]) << 16;
        if (i + 1 < len) b |= ((uint32_t)data[i + 1]) << 8;
        if (i + 2 < len) b |= data[i + 2];
        out += B64_TBL[(b >> 18) & 0x3F];
        out += B64_TBL[(b >> 12) & 0x3F];
        out += (i + 1 < len) ? B64_TBL[(b >> 6) & 0x3F] : '=';
        out += (i + 2 < len) ? B64_TBL[b & 0x3F] : '=';
    }
    txPrintln(out);
}

// ============================================================================
// I2C & OLED SSD1306 / SSD1309 DRIVER
// ============================================================================
static bool i2cProbe(TwoWire& bus, uint8_t addr) {
    bus.beginTransmission(addr);
    return bus.endTransmission() == 0;
}

// Auto-probe device across Bus 0 (Wire, matches main.fzz) then Bus 1 (Wire1)
static bool i2cAutoFind(uint8_t addr1, uint8_t addr2, TwoWire*& outBus, uint8_t& outAddr) {
    if (i2cProbe(Wire, addr1))  { outBus = &Wire;  outAddr = addr1; return true; }
    if (addr2 && i2cProbe(Wire, addr2))  { outBus = &Wire;  outAddr = addr2; return true; }
    if (i2cProbe(Wire1, addr1)) { outBus = &Wire1; outAddr = addr1; return true; }
    if (addr2 && i2cProbe(Wire1, addr2)) { outBus = &Wire1; outAddr = addr2; return true; }
    return false;
}

static void oledCmd(TwoWire& bus, uint8_t addr, uint8_t cmd) {
    bus.beginTransmission(addr);
    bus.write(0x00);
    bus.write(cmd);
    bus.endTransmission();
}

static void oledInit(TwoWire& bus, uint8_t addr) {
    static const uint8_t initSeq[] = {
        0xAE, 0xD5, 0x80, 0xA8, 0x3F, 0xD3, 0x00, 0x40,
        0x8D, 0x14, 0x20, 0x00, 0xA1, 0xC8, 0xDA, 0x12,
        0x81, 0xCF, 0xD9, 0xF1, 0xDB, 0x40, 0xA4, 0xA6, 0xAF
    };
    for (uint8_t c : initSeq) oledCmd(bus, addr, c);
}

static void oledFlush(TwoWire& bus, uint8_t addr, const uint8_t* buf) {
    oledCmd(bus, addr, 0x21); oledCmd(bus, addr, 0); oledCmd(bus, addr, 127);
    oledCmd(bus, addr, 0x22); oledCmd(bus, addr, 0); oledCmd(bus, addr, 7);
    for (int i = 0; i < 1024; i += 32) {
        bus.beginTransmission(addr);
        bus.write(0x40);
        bus.write(&buf[i], 32);
        bus.endTransmission();
    }
}

static inline void bufSetPixel(uint8_t* buf, int x, int y, bool on) {
    if (x < 0 || x >= 128 || y < 0 || y >= 64) return;
    int idx = x + (y >> 3) * 128;
    if (on) buf[idx] |= (1u << (y & 7));
    else buf[idx] &= ~(1u << (y & 7));
}

static void bufFillRoundRect(uint8_t* buf, int x0, int y0, int w, int h, int r, bool on) {
    for (int y = y0; y < y0 + h; y++) {
        for (int x = x0; x < x0 + w; x++) {
            int dx = 0, dy = 0;
            if (x < x0 + r) dx = (x0 + r) - x;
            else if (x >= x0 + w - r) dx = x - (x0 + w - r - 1);
            if (y < y0 + r) dy = (y0 + r) - y;
            else if (y >= y0 + h - r) dy = y - (y0 + h - r - 1);
            if (dx * dx + dy * dy <= r * r) bufSetPixel(buf, x, y, on);
        }
    }
}

static void bufFillCircle(uint8_t* buf, int cx, int cy, int r, bool on) {
    for (int y = -r; y <= r; y++) {
        for (int x = -r; x <= r; x++) {
            if (x * x + y * y <= r * r) bufSetPixel(buf, cx + x, cy + y, on);
        }
    }
}

static void drawOledTestPattern(uint8_t* buf, bool isLeft) {
    memset(buf, 0, 1024);
    for (int x = 0; x < 128; x++) { bufSetPixel(buf, x, 0, true); bufSetPixel(buf, x, 63, true); }
    for (int y = 0; y < 64; y++) { bufSetPixel(buf, 0, y, true); bufSetPixel(buf, 127, y, true); }
    bufFillRoundRect(buf, 48, 16, 32, 32, 6, true);
    bufFillCircle(buf, isLeft ? 58 : 70, 32, 6, false);
}

static void oledApplyFlip(TwoWire& bus, uint8_t addr, bool flip) {
    oledCmd(bus, addr, flip ? 0xA0 : 0xA1);
    oledCmd(bus, addr, flip ? 0xC0 : 0xC8);
}

static void oledApplyHwPower(bool on) {
    if (gOledHwPowered == on) return;
    gOledHwPowered = on;
    uint8_t cmd = on ? 0xAF : 0xAE;
    if (hasOled1) oledCmd(Wire, oled1Addr, cmd);
    if (hasOled2) oledCmd(Wire1, oled2Addr, cmd);
}

static void enterSleepState(const char* reason) {
    gSleeping = true;
    gDarkSinceMs = 0;
    memset(oledBuf1, 0, 1024);
    memset(oledBuf2, 0, 1024);
    if (hasOled1) oledFlush(Wire, oled1Addr, oledBuf1);
    if (hasOled2) oledFlush(Wire1, oled2Addr, oledBuf2);
    oledApplyHwPower(false);
    emitEvent("SLEEP_ENTER", reason);
}

static void exitSleepState(const char* reason) {
    if (gSleeping) gWakeAnimUntilMs = millis() + 1600;
    gSleeping = false;
    gDarkSinceMs = 0;
    oledApplyHwPower(gOledPower);
    emitEvent("WAKE_UP", reason);
}

static void renderEyeToBuffer(
    uint8_t* buf,
    bool isLeft,
    const String& emo,
    int lipLv,
    float rAdj,
    float pAdj,
    bool blink,
    uint32_t nowMs
) {
    memset(buf, 0, 1024);
    if (gSleeping || !gOledPower) return;

    if (blink) {
        bufFillRoundRect(buf, 22, 30, 84, 5, 2, true);
        return;
    }

    int eyeW = 68;
    int eyeH = 44;
    int r = 14;
    int cx = 64 + constrain((int)(rAdj * 0.36f), -16, 16);
    int cy = 32 + constrain((int)(pAdj * 0.25f), -10, 10);

    if (emo == "WAKING") {
        uint32_t rem = (gWakeAnimUntilMs > nowMs) ? (gWakeAnimUntilMs - nowMs) : 0;
        float prog = 1.0f - constrain((float)rem / 1600.0f, 0.0f, 1.0f);
        eyeH = constrain((int)(6 + prog * 38.0f), 6, 44);
        r = constrain(eyeH / 3, 2, 14);
    } else if (emo == "SLEEPY") {
        eyeH = 12;
        r = 4;
    } else if (emo == "THIRSTY" || emo == "SAD") {
        eyeW = 66;
        eyeH = 26;
        r = 7;
    } else if (emo == "SURPRISED") {
        eyeW = 74;
        eyeH = 54;
        r = 25;
    } else if (emo == "DIZZY") {
        eyeW = 72;
        eyeH = 50;
        r = 24;
    } else if (emo == "HAPPY" || emo == "LOVE") {
        eyeH = 40;
        r = 16;
    }

    if (lipLv > 5) {
        int boost = map(lipLv, 0, 100, 0, 14);
        eyeH = constrain(eyeH + boost, 10, 58);
    }

    bufFillRoundRect(buf, cx - eyeW / 2, cy - eyeH / 2, eyeW, eyeH, r, true);

    // Droopy diagonal eyelid mask for THIRSTY / SAD
    if (emo == "THIRSTY" || emo == "SAD") {
        int x0 = cx - eyeW / 2;
        int y0 = cy - eyeH / 2;
        for (int dy = 0; dy < 14; dy++) {
            for (int dx = 0; dx < eyeW; dx++) {
                int cut = isLeft ? ((eyeW - dx) * 14 / eyeW) : (dx * 14 / eyeW);
                if (dy < cut) bufSetPixel(buf, x0 + dx, y0 + dy, false);
            }
        }
    }

    // Happy curve cut from bottom during HAPPY tap boost or LOVE
    if ((emo == "HAPPY" && nowMs < gTapAnimUntilMs) || emo == "LOVE") {
        bufFillCircle(buf, cx, cy + eyeH / 2 + 6, eyeW / 3, false);
    }

    // Pupil / sparkles
    if (eyeH >= 20) {
        if (emo == "DIZZY") {
            float ang = (nowMs % 1000) * 0.006283f + (isLeft ? 0.0f : 3.14159f);
            int px = cx + (int)(cosf(ang) * 9.0f);
            int py = cy + (int)(sinf(ang) * 7.0f);
            bufFillCircle(buf, px, py, 9, false);
            bufFillCircle(buf, px, py, 3, true);
        } else if (emo == "SURPRISED") {
            bufFillCircle(buf, cx, cy, 7, false);
        } else {
            int px = cx + (isLeft ? 2 : -2);
            bufFillCircle(buf, px, cy, 10, false);
            if (emo == "LOVE") {
                bufFillCircle(buf, cx - 12, cy - 10, 3, false);
            }
        }
    }
}

// ============================================================================
// SENSORS: AHT20, BMP280, BH1750, MPU6050 (AUTO DUAL-BUS I2C)
// ============================================================================
static void initAht20() {
    uint8_t addr = 0;
    if (!i2cAutoFind(0x38, 0, ahtBus, addr)) { gErrCodes |= ERR_AHT_FAULT; return; }
    hasAht20 = true;
    ahtBus->beginTransmission(0x38);
    ahtBus->write(0xBE); ahtBus->write(0x08); ahtBus->write(0x00);
    ahtBus->endTransmission();
    delay(15);
}

static void readAht20() {
    if (!hasAht20 || !ahtBus) return;
    uint32_t now = millis();
    if (!ahtPending) {
        ahtBus->beginTransmission(0x38);
        ahtBus->write(0xAC); ahtBus->write(0x33); ahtBus->write(0x00);
        if (ahtBus->endTransmission() == 0) {
            ahtPending = true;
            ahtTriggerMs = now;
        }
        return;
    }
    if (now - ahtTriggerMs < 85) return;
    ahtPending = false;
    if (ahtBus->requestFrom((uint8_t)0x38, (uint8_t)6) == 6) {
        uint8_t d[6];
        for (int i = 0; i < 6; i++) d[i] = ahtBus->read();
        if ((d[0] & 0x80) == 0) {
            uint32_t rawH = ((uint32_t)d[1] << 12) | ((uint32_t)d[2] << 4) | (d[3] >> 4);
            uint32_t rawT = (((uint32_t)d[3] & 0x0F) << 16) | ((uint32_t)d[4] << 8) | d[5];
            float h = (rawH * 100.0f) / 1048576.0f;
            float t = ((rawT * 200.0f) / 1048576.0f) - 50.0f;
            if (h >= 0.0f && h <= 100.0f) gAirHum = h;
            if (t > -20.0f && t < 75.0f) gTempC = t;
        }
    }
}

static uint16_t bmpReadU16LE(uint8_t reg) {
    bmpBus->beginTransmission(bmpAddr);
    bmpBus->write(reg);
    bmpBus->endTransmission(false);
    bmpBus->requestFrom(bmpAddr, (uint8_t)2);
    uint16_t lo = bmpBus->read();
    uint16_t hi = bmpBus->read();
    return (hi << 8) | lo;
}

static void initBmp280() {
    if (!i2cAutoFind(0x76, 0x77, bmpBus, bmpAddr)) { gErrCodes |= ERR_BMP_FAULT; return; }
    hasBmp280 = true;

    bmp_T1 = bmpReadU16LE(0x88);
    bmp_T2 = (int16_t)bmpReadU16LE(0x8A);
    bmp_T3 = (int16_t)bmpReadU16LE(0x8C);
    bmp_P1 = bmpReadU16LE(0x8E);
    bmp_P2 = (int16_t)bmpReadU16LE(0x90);
    bmp_P3 = (int16_t)bmpReadU16LE(0x92);
    bmp_P4 = (int16_t)bmpReadU16LE(0x94);
    bmp_P5 = (int16_t)bmpReadU16LE(0x96);
    bmp_P6 = (int16_t)bmpReadU16LE(0x98);
    bmp_P7 = (int16_t)bmpReadU16LE(0x9A);
    bmp_P8 = (int16_t)bmpReadU16LE(0x9C);
    bmp_P9 = (int16_t)bmpReadU16LE(0x9E);

    bmpBus->beginTransmission(bmpAddr);
    bmpBus->write(0xF4); bmpBus->write(0x27);
    bmpBus->endTransmission();
}

static void readBmp280() {
    if (!hasBmp280 || !bmpBus) return;
    bmpBus->beginTransmission(bmpAddr);
    bmpBus->write(0xF7);
    if (bmpBus->endTransmission(false) != 0) return;
    if (bmpBus->requestFrom(bmpAddr, (uint8_t)6) != 6) return;
    int32_t adc_P = ((int32_t)bmpBus->read() << 12) | ((int32_t)bmpBus->read() << 4) | (bmpBus->read() >> 4);
    int32_t adc_T = ((int32_t)bmpBus->read() << 12) | ((int32_t)bmpBus->read() << 4) | (bmpBus->read() >> 4);

    int32_t var1 = ((((adc_T >> 3) - ((int32_t)bmp_T1 << 1))) * ((int32_t)bmp_T2)) >> 11;
    int32_t var2 = (((((adc_T >> 4) - ((int32_t)bmp_T1)) * ((adc_T >> 4) - ((int32_t)bmp_T1))) >> 12) * ((int32_t)bmp_T3)) >> 14;
    int32_t t_fine = var1 + var2;
    float bt = ((t_fine * 5 + 128) >> 8) / 100.0f;
    if (bt > -20.0f && bt < 85.0f) {
        gBmpTempC = bt;
        if (!hasAht20) gTempC = bt;
    }

    int64_t p1 = ((int64_t)t_fine) - 128000;
    int64_t p2 = p1 * p1 * (int64_t)bmp_P6;
    p2 = p2 + ((p1 * (int64_t)bmp_P5) << 17);
    p2 = p2 + (((int64_t)bmp_P4) << 35);
    p1 = ((p1 * p1 * (int64_t)bmp_P3) >> 8) + ((p1 * (int64_t)bmp_P2) << 12);
    p1 = (((((int64_t)1) << 47) + p1)) * ((int64_t)bmp_P1) >> 33;
    if (p1 == 0) return;
    int64_t p = 1048576 - adc_P;
    p = (((p << 31) - p2) * 3125) / p1;
    p1 = (((int64_t)bmp_P9) * (p >> 13) * (p >> 13)) >> 25;
    p2 = (((int64_t)bmp_P8) * p) >> 19;
    p = ((p + p1 + p2) >> 8) + (((int64_t)bmp_P7) << 4);
    float hpa = (float)p / 25600.0f;
    if (hpa > 800.0f && hpa < 1200.0f) {
        gPressHpa = hpa;
        gAltitudeM = 44330.0f * (1.0f - powf(hpa / 1013.25f, 0.1903f));
    }
}

static void initBh1750() {
    if (!i2cAutoFind(0x23, 0x5C, bhBus, bhAddr)) { gErrCodes |= ERR_BH_FAULT; return; }
    hasBh1750 = true;
    bhBus->beginTransmission(bhAddr);
    bhBus->write(0x10);
    bhBus->endTransmission();
}

static void readBh1750() {
    if (!hasBh1750 || !bhBus) return;
    if (bhBus->requestFrom(bhAddr, (uint8_t)2) == 2) {
        uint16_t raw = ((uint16_t)bhBus->read() << 8) | bhBus->read();
        gLux = raw / 1.2f;
    }
}

static float wrapDeg180(float a) {
    while (a > 180.0f) a -= 360.0f;
    while (a < -180.0f) a += 360.0f;
    return a;
}

static const char* poseStr() {
    float rAdj = wrapDeg180(gRoll - rollOffset);
    float pAdj = wrapDeg180(gPitch - pitchOffset);
    if (gTilt >= 135.0f) return "UPSIDE_DOWN";
    if (gTilt > 45.0f)   return "TIPPED_VERTICAL";
    if (gTilt > 15.0f)   return (fabsf(rAdj) >= fabsf(pAdj)) ? "TILT_LR" : "TILT_FB";
    return "UPRIGHT";
}

// Forward declarations for safety cutoffs triggered from MPU-6050
static void emergencyStopPump();

static bool configureMpu6050Regs() {
    if (!mpuBus) return false;
    auto writeReg = [](uint8_t reg, uint8_t val) -> bool {
        mpuBus->beginTransmission(mpuAddr);
        mpuBus->write(reg);
        mpuBus->write(val);
        return mpuBus->endTransmission() == 0;
    };
    bool ok = true;
    ok &= writeReg(0x6B, 0x01); // Wake up, PLL with X axis gyro reference
    ok &= writeReg(0x19, 0x04); // Sample rate divider -> 200Hz (with DLPF enabled)
    ok &= writeReg(0x1A, 0x03); // DLPF ~44Hz bandwidth to suppress mechanical jitter
    ok &= writeReg(0x1C, 0x00); // Accel +-2g
    ok &= writeReg(0x1B, 0x00); // Gyro +-250 deg/s
    return ok;
}

static bool readMpuSample(
    float &ax, float &ay, float &az,
    float &gxRaw, float &gyRaw, float &gzRaw,
    float &accelMag
) {
    if (!mpuBus) return false;
    mpuBus->beginTransmission(mpuAddr);
    mpuBus->write(0x3B);
    if (mpuBus->endTransmission(false) != 0) return false;
    if (mpuBus->requestFrom(mpuAddr, (uint8_t)14) != 14) return false;

    auto rd16 = []() -> int16_t { return (int16_t)((mpuBus->read() << 8) | mpuBus->read()); };
    int16_t rawAx = rd16();
    int16_t rawAy = rd16();
    int16_t rawAz = rd16();
    rd16(); // temp
    int16_t rawGx = rd16();
    int16_t rawGy = rd16();
    int16_t rawGz = rd16();

    // All-zero frame indicates MPU reset to SLEEP mode or corrupted bus read
    if (rawAx == 0 && rawAy == 0 && rawAz == 0 && rawGx == 0 && rawGy == 0 && rawGz == 0) {
        return false;
    }

    ax = rawAx / 16384.0f;
    ay = rawAy / 16384.0f;
    az = rawAz / 16384.0f;
    gxRaw = rawGx / 131.0f;
    gyRaw = rawGy / 131.0f;
    gzRaw = rawGz / 131.0f;
    accelMag = sqrtf(ax * ax + ay * ay + az * az);
    if (accelMag < 0.05f) return false;
    return true;
}

static void initMpu6050() {
    if (!i2cAutoFind(0x68, 0x69, mpuBus, mpuAddr)) { gErrCodes |= ERR_MPU_FAULT; return; }
    hasMpu = true;
    gErrCodes &= ~ERR_MPU_FAULT;
    configureMpu6050Regs();
    delay(30);

    float sr = 0.0f, sp = 0.0f;
    float sgx = 0.0f, sgy = 0.0f, sgz = 0.0f;
    int ok = 0, gyroOk = 0;
    for (int i = 0; i < 20; i++) {
        float ax, ay, az, gxRaw, gyRaw, gzRaw, accelMag;
        if (readMpuSample(ax, ay, az, gxRaw, gyRaw, gzRaw, accelMag)) {
            if (accelMag > 0.7f && accelMag < 1.3f) {
                sr += atan2f(ay, az) * 57.2957795f;
                sp += atan2f(-ax, sqrtf(ay * ay + az * az)) * 57.2957795f;
                ok++;
                if (fabsf(gxRaw) < 15.0f && fabsf(gyRaw) < 15.0f && fabsf(gzRaw) < 15.0f) {
                    sgx += gxRaw;
                    sgy += gyRaw;
                    sgz += gzRaw;
                    gyroOk++;
                }
            }
        }
        delay(3);
    }
    if (ok >= 8) {
        gRoll = wrapDeg180(sr / ok);
        gPitch = wrapDeg180(sp / ok);
        mpuAngleSeeded = true;
    }
    if (gyroOk >= 8) {
        gxBias = sgx / gyroOk;
        gyBias = sgy / gyroOk;
        gzBias = sgz / gyroOk;
    }

    mpuBadFrames = 0;
    lastMpuMs = millis();
    lastMpuReinitMs = lastMpuMs;
}

static void updateMpu6050() {
    uint32_t now = millis();
    if (!hasMpu || !mpuBus) {
        if (now - lastMpuReinitMs >= 3000) {
            lastMpuReinitMs = now;
            if (i2cAutoFind(0x68, 0x69, mpuBus, mpuAddr) && configureMpu6050Regs()) {
                hasMpu = true;
                mpuAngleSeeded = false;
                mpuBadFrames = 0;
                gErrCodes &= ~ERR_MPU_FAULT;
                lastMpuMs = now;
            }
        }
        return;
    }

    float dt = (now - lastMpuMs) / 1000.0f;
    if (dt < 0.01f) return;
    lastMpuMs = now;
    if (dt > 0.05f) dt = 0.05f;

    float ax, ay, az, gxRaw, gyRaw, gzRaw, accelMag;
    if (!readMpuSample(ax, ay, az, gxRaw, gyRaw, gzRaw, accelMag)) {
        if (mpuBadFrames < 255) mpuBadFrames++;
        gDynG = 0.0f;
        if (mpuBadFrames >= 5 && (now - lastMpuReinitMs >= 500)) {
            lastMpuReinitMs = now;
            configureMpu6050Regs();
            if (mpuBadFrames == 5) {
                emitEvent("MPU_RECOVER", "Tu dong danh thuc lai MPU6050");
            }
        }
        return;
    }

    mpuBadFrames = 0;
    gErrCodes &= ~ERR_MPU_FAULT;
    gAx = ax;
    gAy = ay;
    gAz = az;
    gGx = gxRaw - gxBias;
    gGy = gyRaw - gyBias;
    gGz = gzRaw - gzBias;

    gDynG = fabsf(accelMag - 1.0f);

    // Online slow gyro bias tracking when stationary
    if (gDynG < 0.04f && fabsf(gGx) < 1.5f && fabsf(gGy) < 1.5f && fabsf(gGz) < 1.5f) {
        gxBias += gGx * 0.002f;
        gyBias += gGy * 0.002f;
        gzBias += gGz * 0.002f;
    }

    float accRoll  = atan2f(gAy, gAz) * 57.2957795f;
    float accPitch = atan2f(-gAx, sqrtf(gAy * gAy + gAz * gAz)) * 57.2957795f;
    if (!mpuAngleSeeded) {
        gRoll = accRoll;
        gPitch = accPitch;
        mpuAngleSeeded = true;
    } else {
        float predRoll  = wrapDeg180(gRoll + gGx * dt);
        float predPitch = wrapDeg180(gPitch + gGy * dt);
        float alpha = (accelMag >= 0.75f && accelMag <= 1.25f) ? (dt / (0.25f + dt)) : 0.01f;
        gRoll  = wrapDeg180(predRoll + alpha * wrapDeg180(accRoll - predRoll));
        gPitch = wrapDeg180(predPitch + alpha * wrapDeg180(accPitch - predPitch));
    }
    if (fabsf(gGz) > 0.6f) gYaw = wrapDeg180(gYaw + gGz * dt);

    float rAdj = wrapDeg180(gRoll - rollOffset);
    float pAdj = wrapDeg180(gPitch - pitchOffset);
    float cosUp = constrain(cosf(rAdj * 0.0174532925f) * cosf(pAdj * 0.0174532925f), -1.0f, 1.0f);
    gTilt = acosf(cosUp) * 57.2957795f;

    if (gTilt > 45.0f && !gTiltCritical) {
        gTiltCritical = true;
        if (gSleeping) {
            exitSleepState("Danh thuc do nghieng chau");
        }
        if (pumpHwOn || pumpPhase != PUMP_IDLE) {
            emergencyStopPump();
        }
        emitEvent("CRITICAL_TILT", "Chau cay bi nghieng > 45 do!");
    } else if (gTilt < 35.0f && gTiltCritical) {
        gTiltCritical = false;
        emitEvent("TILT_NORMAL", "Chau cay da dung thang tro lai");
    }

    // Wake sensitivity (10..100) scales tap threshold from ~0.55g down to ~0.18g
    float tapThrG = 0.55f - (constrain((int)gWakeSens, 10, 100) - 10) * (0.37f / 90.0f);
    if (gDynG > 1.2f && (now - lastShakeMs > 1500)) {
        lastShakeMs = now;
        if (gSleeping) {
            exitSleepState("Danh thuc bang lac chau");
        }
        emitEvent("SHAKE_PANIC", "Chau cay bi lac manh!");
    } else if (gDynG > tapThrG && gDynG <= 1.2f && (now - lastTapMs > 350)) {
        uint32_t gap = now - lastTapMs;
        lastTapMs = now;
        if (gSleeping) {
            exitSleepState("Danh thuc bang cham nhe");
        } else {
            gTapAnimUntilMs = now + 1800;
            if (gap < 850) emitEvent("DOUBLE_TAP", "Go nhe 2 cai xoa dau");
            else emitEvent("TAP", "Go nhe thanh chau");
        }
    }
}

// ============================================================================
// MICROPHONE INMP441 (I2S_NUM_0 RX)
// ============================================================================
static void sendLosslessUtteranceToPC(const char* reason) {
    if (!gRecBuf || gRecLen < 2400) { // ignore < 0.15s
        gRecLen = 0;
        gMicRecState = MIC_IDLE;
        return;
    }
    txPrintf("PCM_START:{\"sr\":%u,\"samples\":%u,\"reason\":\"%s\",\"gain\":%.2f}\n",
             (unsigned)MIC_SAMPLE_RATE, (unsigned)gRecLen, reason, gMicGain);
    const size_t chunkSamples = 512;
    uint32_t seq = 0;
    String line;
    line.reserve(1420);
    for (size_t offset = 0; offset < gRecLen; offset += chunkSamples) {
        size_t n = min(chunkSamples, gRecLen - offset);
        const uint8_t* raw = reinterpret_cast<const uint8_t*>(&gRecBuf[offset]);
        size_t byteLen = n * sizeof(int16_t);
        line = "PCM_B64:";
        line += String(seq++);
        line += ":";
        for (size_t i = 0; i < byteLen; i += 3) {
            uint32_t b = ((uint32_t)raw[i]) << 16;
            if (i + 1 < byteLen) b |= ((uint32_t)raw[i + 1]) << 8;
            if (i + 2 < byteLen) b |= raw[i + 2];
            line += B64_TBL[(b >> 18) & 0x3F];
            line += B64_TBL[(b >> 12) & 0x3F];
            line += (i + 1 < byteLen) ? B64_TBL[(b >> 6) & 0x3F] : '=';
            line += (i + 2 < byteLen) ? B64_TBL[b & 0x3F] : '=';
        }
        txPrintln(line);
        if ((seq & 7) == 0) Serial.flush();
    }
    txPrintf("PCM_END:{\"chunks\":%u,\"samples\":%u}\n", (unsigned)seq, (unsigned)gRecLen);
    Serial.flush();
    i2s_zero_dma_buffer(I2S_NUM_0);
    gRecLen = 0;
    gPrerollWrite = 0;
    gPrerollFull = false;
    gMicRecState = MIC_IDLE;
}

static void copyPrerollToRec() {
    if (!gRecBuf) return;
    gRecLen = 0;
    if (!gPrerollFull) {
        memcpy(gRecBuf, gPrerollBuf, gPrerollWrite * sizeof(int16_t));
        gRecLen = gPrerollWrite;
    } else {
        size_t tail = MIC_PREROLL_LEN - gPrerollWrite;
        memcpy(gRecBuf, &gPrerollBuf[gPrerollWrite], tail * sizeof(int16_t));
        memcpy(&gRecBuf[tail], gPrerollBuf, gPrerollWrite * sizeof(int16_t));
        gRecLen = MIC_PREROLL_LEN;
    }
}

static void initMic() {
    gRecBuf = static_cast<int16_t*>(heap_caps_malloc(MIC_PSRAM_MAX * sizeof(int16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (gRecBuf) {
        gRecCapacity = MIC_PSRAM_MAX;
    } else {
        gRecBuf = static_cast<int16_t*>(malloc(MIC_SRAM_MAX * sizeof(int16_t)));
        gRecCapacity = gRecBuf ? MIC_SRAM_MAX : 0;
    }

    i2s_config_t cfg = {};
    cfg.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX);
    cfg.sample_rate = MIC_SAMPLE_RATE;
    cfg.bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT;
    cfg.channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT;
    cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
    cfg.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
    cfg.dma_buf_count = 8;
    cfg.dma_buf_len = 256;
    cfg.use_apll = false;

    i2s_pin_config_t pins = {};
    pins.mck_io_num   = I2S_PIN_NO_CHANGE;
    pins.bck_io_num   = MIC_SCK_PIN;
    pins.ws_io_num    = MIC_WS_PIN;
    pins.data_out_num = I2S_PIN_NO_CHANGE;
    pins.data_in_num  = MIC_SD_PIN;

    if (i2s_driver_install(I2S_NUM_0, &cfg, 0, nullptr) == ESP_OK) {
        if (i2s_set_pin(I2S_NUM_0, &pins) == ESP_OK) {
            i2s_zero_dma_buffer(I2S_NUM_0);
            hasMic = true;
            return;
        }
        i2s_driver_uninstall(I2S_NUM_0);
    }
    gErrCodes |= ERR_MIC_FAULT;
}

static void pollMic() {
    if (!hasMic) return;
    static int32_t rawBuf[512]; // 256 stereo frames (16ms @ 16kHz)
    static int16_t pcm16[256];
    size_t bytesRead = 0;
    if (i2s_read(I2S_NUM_0, rawBuf, sizeof(rawBuf), &bytesRead, 0) != ESP_OK || bytesRead < sizeof(int32_t) * 16) return;

    size_t frames = bytesRead / (sizeof(int32_t) * 2);
    size_t step64 = max((size_t)1, frames / 64);
    double sumSq = 0.0;
    float maxAbs = 0.0f;

    for (size_t i = 0; i < frames; i++) {
        int32_t left24  = rawBuf[i * 2] >> 8;
        int32_t right24 = rawBuf[i * 2 + 1] >> 8;
        int32_t s24 = (gMicChanMode == 1) ? left24 : ((gMicChanMode == 2) ? right24 : ((abs(left24) >= abs(right24)) ? left24 : right24));

        float norm = static_cast<float>(s24) / 8388608.0f;
        gMicDcOffset = 0.995f * gMicDcOffset + 0.005f * norm;
        float ac = (norm - gMicDcOffset) * gMicGain * 6.0f;
        if (ac > 1.0f) ac = 1.0f;
        if (ac < -1.0f) ac = -1.0f;

        pcm16[i] = static_cast<int16_t>(ac * 32767.0f);
        float a = fabsf(ac);
        if (a > maxAbs) maxAbs = a;
        sumSq += static_cast<double>(ac * ac);

        size_t wIdx = i / step64;
        if (wIdx < 64) gMicWave64[wIdx] = static_cast<int8_t>(constrain((int)(ac * 100.0f), -100, 100));
    }

    float instRms = sqrtf(static_cast<float>(sumSq / max((size_t)1, frames))) * 100.0f;
    gMicRms  = constrain((int)instRms, 0, 100);
    gMicPeak = constrain((int)(maxAbs * 100.0f), 0, 100);
    float rmsNorm = instRms / 100.0f;
    gMicDbfs = (rmsNorm > 0.00003f) ? (20.0f * log10f(rmsNorm)) : -90.0f;
    gMicVadNow = (instRms >= gMicVadThr);

    if (gMicRawStream) {
        sendBase64AudioChunk(pcm16, frames);
    }

    // Fixed-duration recording (MIC_REC:<sec>)
    if (gMicRecState == MIC_FIXED_REC && gRecBuf) {
        size_t space = (gRecTarget > gRecLen) ? (gRecTarget - gRecLen) : 0;
        size_t toCopy = min(frames, space);
        if (toCopy > 0) {
            memcpy(&gRecBuf[gRecLen], pcm16, toCopy * sizeof(int16_t));
            gRecLen += toCopy;
        }
        if (gRecLen >= gRecTarget) {
            sendLosslessUtteranceToPC("MANUAL_REC");
        }
        return;
    }

    // Anti-echo guard while PC speaker or onboard speaker is active
    bool spkActive = (gLipLevel > 2) || (millis() - lastLipMs < 400) || gSpkToneActive || gSpkBusy;
    if (!gMicStream || !gRecBuf || spkActive) {
        if (gMicRecState == MIC_VAD_REC) {
            gMicRecState = MIC_IDLE;
            gRecLen = 0;
        }
        return;
    }

    if (gMicRecState == MIC_IDLE) {
        for (size_t i = 0; i < frames; i++) {
            gPrerollBuf[gPrerollWrite++] = pcm16[i];
            if (gPrerollWrite >= MIC_PREROLL_LEN) {
                gPrerollWrite = 0;
                gPrerollFull = true;
            }
        }
        if (gMicVadNow) {
            copyPrerollToRec();
            gVadSilenceSamp = 0;
            gMicRecState = MIC_VAD_REC;
            emitEvent("VAD_START", "Phat hien giong noi");
        }
    } else if (gMicRecState == MIC_VAD_REC) {
        size_t space = (gRecCapacity > gRecLen) ? (gRecCapacity - gRecLen) : 0;
        size_t toCopy = min(frames, space);
        if (toCopy > 0) {
            memcpy(&gRecBuf[gRecLen], pcm16, toCopy * sizeof(int16_t));
            gRecLen += toCopy;
        }
        if (gMicVadNow) gVadSilenceSamp = 0;
        else gVadSilenceSamp += frames;

        if (gVadSilenceSamp >= (MIC_SAMPLE_RATE * 85 / 100) || gRecLen >= gRecCapacity) {
            sendLosslessUtteranceToPC("AUTO_VAD");
        }
    }
}

// ============================================================================
// SPEAKER MAX98357A (I2S_NUM_1 TX — PSRAM RING BUFFER + FREERTOS TX TASK)
// ============================================================================
static inline size_t spkRingUsed() {
    if (!gSpkRingCap) return 0;
    return (gSpkRingHead - gSpkRingTail) & (gSpkRingCap - 1);
}

static inline size_t spkRingFree() {
    if (!gSpkRingCap) return 0;
    return (gSpkRingCap - 1) - spkRingUsed();
}

static inline uint32_t spkRingBufMs() {
    if (!gSpkRate) return 0;
    return (uint32_t)((spkRingUsed() * 1000UL) / gSpkRate);
}

static void spkRingClear() {
    gSpkRingTail    = gSpkRingHead;
    gSpkPcmPrimed   = false;
    gSpkFirstPushMs = 0;
}

static size_t spkRingPush(const int16_t* samples, size_t count) {
    if (!gSpkRingBuf || !gSpkRingCap || !samples || count == 0) return 0;
    if (spkRingUsed() == 0 && gSpkFirstPushMs == 0) {
        gSpkFirstPushMs = millis();
    }
    const size_t mask = gSpkRingCap - 1;
    size_t avail = spkRingFree();
    size_t n = (count < avail) ? count : avail;
    size_t h = gSpkRingHead;
    for (size_t i = 0; i < n; i++) {
        gSpkRingBuf[h] = samples[i];
        h = (h + 1) & mask;
    }
    gSpkRingHead = h;
    return n;
}

static inline void spkWriteStereoFrame(int16_t* dst, int idx, int16_t s) {
    if (gSpkOutChan == SPK_CH_LEFT) {
        dst[idx * 2]     = s;
        dst[idx * 2 + 1] = 0;
    } else if (gSpkOutChan == SPK_CH_RIGHT) {
        dst[idx * 2]     = 0;
        dst[idx * 2 + 1] = s;
    } else {
        dst[idx * 2]     = s;
        dst[idx * 2 + 1] = s;
    }
}

static void applySpkSdMode(SpkSdMode m) {
    gSpkSdMode = m;
    if (m == SPK_SD_FLOAT) {
        pinMode(gSpkSdPin, INPUT);
    } else if (m == SPK_SD_HIGH) {
        pinMode(gSpkSdPin, OUTPUT);
        digitalWrite(gSpkSdPin, HIGH);
    } else {
        pinMode(gSpkSdPin, OUTPUT);
        digitalWrite(gSpkSdPin, LOW);
    }
}

static void deinitSpkI2s() {
    if (gSpkMutex) xSemaphoreTake(gSpkMutex, portMAX_DELAY);
    if (hasSpkI2s) {
        i2s_zero_dma_buffer(I2S_NUM_1);
        i2s_driver_uninstall(I2S_NUM_1);
        hasSpkI2s = false;
    }
    if (gSpkMutex) xSemaphoreGive(gSpkMutex);
}

static bool ensureSpkI2s() {
    if (hasSpkI2s) return true;
    if (gSpkMutex) xSemaphoreTake(gSpkMutex, portMAX_DELAY);
    if (hasSpkI2s) {
        if (gSpkMutex) xSemaphoreGive(gSpkMutex);
        return true;
    }
    i2s_config_t cfg = {};
    cfg.mode                 = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_TX);
    cfg.sample_rate          = gSpkRate;
    cfg.bits_per_sample      = I2S_BITS_PER_SAMPLE_16BIT;
    cfg.channel_format       = I2S_CHANNEL_FMT_RIGHT_LEFT;
    cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
    cfg.intr_alloc_flags     = ESP_INTR_FLAG_LEVEL1;
    cfg.dma_buf_count        = 8;
    cfg.dma_buf_len          = 128;
    cfg.use_apll             = false;
    cfg.tx_desc_auto_clear   = true;

    i2s_pin_config_t pins = {};
    pins.mck_io_num   = I2S_PIN_NO_CHANGE;
    pins.bck_io_num   = gSpkBclkPin;
    pins.ws_io_num    = gSpkLrclkPin;
    pins.data_out_num = gSpkDinPin;
    pins.data_in_num  = I2S_PIN_NO_CHANGE;

    bool ok = false;
    if (i2s_driver_install(I2S_NUM_1, &cfg, 0, nullptr) == ESP_OK) {
        if (i2s_set_pin(I2S_NUM_1, &pins) == ESP_OK) {
            i2s_zero_dma_buffer(I2S_NUM_1);
            hasSpkI2s = true;
            ok = true;
        } else {
            i2s_driver_uninstall(I2S_NUM_1);
        }
    }
    if (gSpkMutex) xSemaphoreGive(gSpkMutex);
    return ok;
}

static void spkTxTask(void* /*arg*/) {
    static int16_t stereoBuf[128 * 2];
    bool wasPlaying = false;
    for (;;) {
        if (!hasSpkI2s || gSpkSdMode == SPK_SD_LOW) {
            gSpkBusy = false;
            wasPlaying = false;
            vTaskDelay(pdMS_TO_TICKS(10));
            continue;
        }

        if (gSpkToneActive) {
            if ((int32_t)(millis() - gSpkToneEndMs) >= 0) {
                gSpkToneActive = false;
                if (gSpkMutex && xSemaphoreTake(gSpkMutex, pdMS_TO_TICKS(20)) == pdTRUE) {
                    if (hasSpkI2s) i2s_zero_dma_buffer(I2S_NUM_1);
                    xSemaphoreGive(gSpkMutex);
                }
                gSpkBusy = (spkRingUsed() > 0);
                wasPlaying = false;
                continue;
            }
            const float scale = (gSpkToneVol * 0.01f) * 28000.0f;
            const float inc   = (6.2831853f * gSpkToneFreq) / (float)gSpkRate;
            for (int i = 0; i < 128; i++) {
                int16_t s = (int16_t)(sinf(gSpkTonePhase) * scale);
                gSpkTonePhase += inc;
                if (gSpkTonePhase >= 6.2831853f) gSpkTonePhase -= 6.2831853f;
                spkWriteStereoFrame(stereoBuf, i, s);
            }
            gSpkBusy = true;
            wasPlaying = true;
            if (gSpkMutex && xSemaphoreTake(gSpkMutex, pdMS_TO_TICKS(20)) == pdTRUE) {
                if (hasSpkI2s) {
                    size_t written = 0;
                    i2s_write(I2S_NUM_1, stereoBuf, sizeof(stereoBuf), &written, pdMS_TO_TICKS(25));
                }
                xSemaphoreGive(gSpkMutex);
            }
            continue;
        }

        size_t avail = spkRingUsed();
        if (avail > 0) {
            if (!gSpkPcmPrimed) {
                size_t target = (size_t)((gSpkRate * (uint32_t)gSpkPrebufMs) / 1000UL);
                if (target > gSpkRingCap / 2) target = gSpkRingCap / 2;
                uint32_t waited = gSpkFirstPushMs ? (millis() - gSpkFirstPushMs) : 0;
                if (avail < target && waited < 140UL) {
                    gSpkBusy = true;
                    vTaskDelay(pdMS_TO_TICKS(4));
                    continue;
                }
                gSpkPcmPrimed = true;
            }
            const size_t mask = gSpkRingCap - 1;
            size_t n = (avail < 128) ? avail : 128;
            size_t t = gSpkRingTail;
            const float volScale = gSpkVol * 0.01f;
            for (size_t i = 0; i < n; i++) {
                int32_t v = (int32_t)((float)gSpkRingBuf[t] * volScale);
                if (v > 32767) v = 32767;
                if (v < -32768) v = -32768;
                spkWriteStereoFrame(stereoBuf, (int)i, (int16_t)v);
                t = (t + 1) & mask;
            }
            gSpkRingTail = t;
            for (size_t i = n; i < 128; i++) {
                spkWriteStereoFrame(stereoBuf, (int)i, 0);
            }
            gSpkBusy = true;
            wasPlaying = true;
            if (gSpkMutex && xSemaphoreTake(gSpkMutex, pdMS_TO_TICKS(20)) == pdTRUE) {
                if (hasSpkI2s) {
                    size_t written = 0;
                    i2s_write(I2S_NUM_1, stereoBuf, sizeof(stereoBuf), &written, pdMS_TO_TICKS(25));
                }
                xSemaphoreGive(gSpkMutex);
            }
            continue;
        }

        if (wasPlaying) {
            wasPlaying = false;
            gSpkPcmPrimed = false;
            gSpkFirstPushMs = 0;
            if (gSpkMutex && xSemaphoreTake(gSpkMutex, pdMS_TO_TICKS(20)) == pdTRUE) {
                if (hasSpkI2s) i2s_zero_dma_buffer(I2S_NUM_1);
                xSemaphoreGive(gSpkMutex);
            }
        }
        gSpkBusy = false;
        vTaskDelay(pdMS_TO_TICKS(5));
    }
}

static void initSpeakerSystem() {
    gSpkMutex = xSemaphoreCreateMutex();
    gSpkRingBuf = static_cast<int16_t*>(
        heap_caps_malloc(SPK_RING_PSRAM_SAMPLES * sizeof(int16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)
    );
    if (gSpkRingBuf) {
        gSpkRingCap = SPK_RING_PSRAM_SAMPLES;
    } else {
        gSpkRingBuf = static_cast<int16_t*>(malloc(SPK_RING_SRAM_SAMPLES * sizeof(int16_t)));
        gSpkRingCap = gSpkRingBuf ? SPK_RING_SRAM_SAMPLES : 0;
    }
    spkRingClear();
    xTaskCreatePinnedToCore(spkTxTask, "spk_tx", 4096, nullptr, 2, &gSpkTaskHandle, 0);
}

static void pollSpeaker() {
    // Handled asynchronously on Core 0 by spkTxTask (immune to OLED I2C flush stalls)
}

// ============================================================================
// PUMP HARDWARE OUTPUT (DIGITAL + PWM) & WATERING P3
// ============================================================================
static void detachPumpPwm() {
    if (!pumpPwmAttached) return;
#if defined(ESP_ARDUINO_VERSION_MAJOR) && (ESP_ARDUINO_VERSION_MAJOR >= 3)
    ledcDetach(PUMP_RELAY_PIN);
#else
    ledcDetachPin(PUMP_RELAY_PIN);
#endif
    pumpPwmAttached = false;
}

static void applyPumpHardware(bool on) {
    if (on != pumpHwOn) {
        pumpHwOn = on;
        pumpOnSinceMs = on ? millis() : 0;
    }
    const bool wantActive = pumpHwOn && (pumpPwmPct > 0);
    if (!wantActive || pumpPwmPct >= 100) {
        detachPumpPwm();
        pinMode(PUMP_RELAY_PIN, OUTPUT);
        int lvl = wantActive ? (pumpActiveHigh ? HIGH : LOW)
                             : (pumpActiveHigh ? LOW : HIGH);
        digitalWrite(PUMP_RELAY_PIN, lvl);
        return;
    }
    uint8_t duty = (uint8_t)map((long)pumpPwmPct, 0, 100, 0, 255);
    if (!pumpActiveHigh) duty = 255 - duty;
#if defined(ESP_ARDUINO_VERSION_MAJOR) && (ESP_ARDUINO_VERSION_MAJOR >= 3)
    if (!pumpPwmAttached) {
        ledcAttach(PUMP_RELAY_PIN, PUMP_PWM_FREQ_HZ, PUMP_PWM_RES);
        pumpPwmAttached = true;
    }
    ledcWrite(PUMP_RELAY_PIN, duty);
#else
    if (!pumpPwmAttached) {
        ledcSetup(PUMP_PWM_CH, PUMP_PWM_FREQ_HZ, PUMP_PWM_RES);
        ledcAttachPin(PUMP_RELAY_PIN, PUMP_PWM_CH);
        pumpPwmAttached = true;
    }
    ledcWrite(PUMP_PWM_CH, duty);
#endif
}

static void emergencyStopPump() {
    applyPumpHardware(false);
    pumpPhase = PUMP_IDLE;
    pumpDirectEndMs = 0;
    emitEvent("ESTOP", "Dung bom khan cap");
}

static void startWaterPulse(uint32_t durMs = 3000) {
    if (!gTankOk) {
        emitEvent("TANK_EMPTY", "Can binh XKC-Y25, khoa bom!");
        return;
    }
    if (gTiltCritical) {
        emitEvent("CRITICAL_TILT", "Chau nghieng > 45 do, khoa bom!");
        return;
    }
    if (gSoilPct >= 80.0f) {
        gErrCodes |= ERR_OVERWATER;
        emitEvent("SOIL_OVERWATER", "Dat qua am (>80%), khoa chong ung!");
        return;
    }
    if (consecutiveCycles >= pumpMaxCycles) {
        gErrCodes |= ERR_WATER_FAULT;
        emitEvent("WATERING_FAULT_ERROR", "Qua gioi han chu ky khong am dat, khoa bom!");
        return;
    }
    if (pumpPhase != PUMP_IDLE) return;
    pumpPulseDurMs   = constrain(durMs, 500UL, 15000UL);
    preWaterSoilPct  = gSoilPct;
    pumpPhase        = PUMP_RUNNING_3S;
    pumpPhaseStartMs = millis();
    consecutiveCycles++;
    dailyCycles++;
    applyPumpHardware(true);
    emitEvent("PUMP_START", "Bat bom xung an toan P3");
}

static inline int soilAdcToEstMv(int adc) {
    return (constrain(adc, 0, 4095) * 3300) / 4095;
}

static void recomputeSoilPct() {
    int rawSpan = soilDryAdc - soilWetAdc;
    if (rawSpan >= SOIL_MIN_SPAN_ADC) {
        float pct = (float)(soilDryAdc - gSoilAdc) * 100.0f / (float)rawSpan;
        gSoilPct = constrain(pct, 0.0f, 100.0f);
    } else {
        gSoilPct = 0.0f;
    }
}

static void sampleSoilSensor() {
    int raw = analogRead(SOIL_ADC_PIN);
    int mv  = analogReadMilliVolts(SOIL_ADC_PIN);
    soilBuf[soilIdx]   = raw;
    soilMvBuf[soilIdx] = mv;
    soilIdx = (soilIdx + 1) % 16;
    if (soilIdx == 0) soilFilled = true;
    int cnt = soilFilled ? 16 : soilIdx;
    long sumRaw = 0, sumMv = 0;
    for (int i = 0; i < cnt; i++) { sumRaw += soilBuf[i]; sumMv += soilMvBuf[i]; }
    gSoilAdc = (int)(sumRaw / max(1, cnt));
    gSoilMv  = (int)(sumMv / max(1, cnt));
    recomputeSoilPct();
}

static void updateSoilAndWater() {
    sampleSoilSensor();

    if (gSoilPct >= 80.0f) {
        if ((gErrCodes & ERR_OVERWATER) == 0) {
            gErrCodes |= ERR_OVERWATER;
            if (pumpPhase == PUMP_RUNNING_3S) {
                emergencyStopPump();
            }
            emitEvent("SOIL_OVERWATER", "Dat >= 80%, kich hoat khoa chong ung");
        }
    } else if (gSoilPct < 77.0f) {
        gErrCodes &= ~ERR_OVERWATER;
    }

    if (gSoilPct < (float)thresholdPct && !soilDryEventSent) {
        soilDryEventSent = true;
        emitEvent("SOIL_DRY", "Do am dat xuong duoi nguong");
    } else if (gSoilPct >= (float)(thresholdPct + 5) && soilDryEventSent) {
        soilDryEventSent = false;
    }

    // XKC-Y25 debounce
    uint32_t now = millis();
    int lvl = digitalRead(WATER_LEVEL_PIN);
    if (lvl != xkcCandidate) {
        xkcCandidate = lvl;
        xkcCandidateMs = now;
    } else if ((now - xkcCandidateMs >= xkcDebounceMs) && xkcStable != xkcCandidate) {
        xkcStable = xkcCandidate;
        bool prevTank = gTankOk;
        gTankOk = xkcActiveLow ? (xkcStable == LOW) : (xkcStable == HIGH);
        if (gTankOk) gErrCodes &= ~ERR_TANK_EMPTY;
        else gErrCodes |= ERR_TANK_EMPTY;

        if (prevTank && !gTankOk) {
            if (pumpMode != PMODE_MANUAL || pumpPhase == PUMP_RUNNING_3S) {
                emergencyStopPump();
            }
            emitEvent("TANK_EMPTY", "Can binh XKC-Y25!");
        } else if (!prevTank && gTankOk) {
            emitEvent("TANK_REFILLED", "Da cham day binh nuoc XKC-Y25");
        }
    }

    // Pump state machine + Max Run Safety
    if (pumpHwOn && pumpMaxRunSec > 0 && (now - pumpOnSinceMs >= pumpMaxRunSec * 1000UL)) {
        applyPumpHardware(false);
        pumpPhase = PUMP_IDLE;
        pumpDirectEndMs = 0;
        emitEvent("PUMP_MAX_RUN", "Ngat bom do vuot thoi gian chay toi da!");
    }

    if (pumpPhase == PUMP_DIRECT && pumpDirectEndMs > 0 && (int32_t)(now - pumpDirectEndMs) >= 0) {
        applyPumpHardware(false);
        pumpPhase = PUMP_IDLE;
        pumpDirectEndMs = 0;
        emitEvent("PUMP_STOP", "Hoan thanh xung bom truc tiep");
    } else if (pumpPhase == PUMP_RUNNING_3S && (now - pumpPhaseStartMs >= pumpPulseDurMs)) {
        applyPumpHardware(false);
        pumpPhase = PUMP_SOAKING_2S;
        pumpPhaseStartMs = now;
    } else if (pumpPhase == PUMP_SOAKING_2S && (now - pumpPhaseStartMs >= pumpSoakDurMs)) {
        pumpPhase = PUMP_MEASURING;
        pumpPhaseStartMs = now;
    } else if (pumpPhase == PUMP_MEASURING && (now - pumpPhaseStartMs >= pumpMeasureDurMs)) {
        pumpPhase = PUMP_IDLE;
        if (gSoilPct >= preWaterSoilPct + 2.0f || gSoilPct >= thresholdPct) {
            consecutiveCycles = 0;
            gErrCodes &= ~ERR_WATER_FAULT;
        } else if (consecutiveCycles >= pumpMaxCycles) {
            gErrCodes |= ERR_WATER_FAULT;
            emitEvent("WATERING_FAULT_ERROR", "Qua chu ky lien tiep khong tang do am!");
        }
    }

    if (pumpMode == PMODE_AUTO && pumpPhase == PUMP_IDLE && gTankOk && !gTiltCritical &&
        gSoilPct < 80.0f && consecutiveCycles < pumpMaxCycles) {
        if (gSoilPct < (float)thresholdPct) {
            startWaterPulse(pumpPulseDurMs);
        }
    }
}

// ============================================================================
// TELEMETRY & DIAGNOSTICS OUTPUT
// ============================================================================
static const char* pumpPhaseStr() {
    switch (pumpPhase) {
        case PUMP_RUNNING_3S: return "PUMPING_3S";
        case PUMP_SOAKING_2S: return "SOAKING_2S";
        case PUMP_MEASURING:  return "MEASURING";
        case PUMP_DIRECT:     return "DIRECT";
        default:              return "IDLE";
    }
}

static uint32_t currentPumpRemMs() {
    uint32_t now = millis();
    if (pumpPhase == PUMP_RUNNING_3S) {
        uint32_t elapsed = now - pumpPhaseStartMs;
        return (pumpPulseDurMs > elapsed) ? (pumpPulseDurMs - elapsed) : 0;
    }
    if (pumpPhase == PUMP_SOAKING_2S) {
        uint32_t elapsed = now - pumpPhaseStartMs;
        return (pumpSoakDurMs > elapsed) ? (pumpSoakDurMs - elapsed) : 0;
    }
    if (pumpPhase == PUMP_MEASURING) {
        uint32_t elapsed = now - pumpPhaseStartMs;
        return (pumpMeasureDurMs > elapsed) ? (pumpMeasureDurMs - elapsed) : 0;
    }
    if (pumpPhase == PUMP_DIRECT && pumpDirectEndMs > 0 && (int32_t)(pumpDirectEndMs - now) > 0) {
        return pumpDirectEndMs - now;
    }
    return 0;
}

static const char* pumpModeStr() {
    switch (pumpMode) {
        case PMODE_MANUAL:  return "MANUAL";
        case PMODE_PROTECT: return "PROTECT";
        default:            return "AUTO";
    }
}

static const char* spkSdStr() {
    switch (gSpkSdMode) {
        case SPK_SD_HIGH:  return "HIGH";
        case SPK_SD_FLOAT: return "FLOAT";
        default:           return "LOW";
    }
}

static void emitTelemetry() {
    uint32_t runMs = pumpHwOn ? (millis() - pumpOnSinceMs) : 0;
    uint32_t remMs = currentPumpRemMs();
    bool wifiOk = (WiFi.status() == WL_CONNECTED);
    bool tcpOk  = gTcpClient.connected();
    int  rssi   = wifiOk ? (int)WiFi.RSSI() : -99;
    String ipStr = wifiOk ? WiFi.localIP().toString() : String("0.0.0.0");
    float rAdj  = wrapDeg180(gRoll - rollOffset);
    float pAdj  = wrapDeg180(gPitch - pitchOffset);

    txPrintf(
        "TEL:{\"soil_pct\":%.1f,\"soil_adc\":%d,\"soil_mv\":%d,"
        "\"soil_dry_adc\":%d,\"soil_wet_adc\":%d,\"soil_dry_mv\":%d,\"soil_wet_mv\":%d,"
        "\"temp_c\":%.1f,\"bmp_temp_c\":%.1f,\"air_hum_pct\":%.1f,"
        "\"light_lux\":%.0f,\"press_hpa\":%.1f,\"altitude_m\":%.1f,"
        "\"tank_ok\":%s,\"xkc_raw\":%d,\"pump_on\":%s,\"pump_pwm\":%u,"
        "\"pump_phase\":\"%s\",\"pump_rem_ms\":%lu,\"pump_mode\":\"%s\",\"threshold_pct\":%d,"
        "\"consecutive_cycles\":%u,\"max_cycles\":%u,\"daily_cycles\":%u,\"pump_run_ms\":%lu,"
        "\"roll\":%.1f,\"pitch\":%.1f,\"yaw\":%.1f,\"tilt_deg\":%.1f,\"pose\":\"%s\",\"dyn_g\":%.2f,"
        "\"ax\":%.3f,\"ay\":%.3f,\"az\":%.3f,\"gx\":%.1f,\"gy\":%.1f,\"gz\":%.1f,"
        "\"mpu_int\":%d,\"emotion\":\"%s\",\"power_state\":\"%s\","
        "\"oled_mode\":\"%s\",\"island_sync\":%s,"
        "\"mic_rms\":%d,\"mic_rms_norm\":%.3f,\"mic_peak\":%d,\"mic_dbfs\":%.1f,\"mic_db\":%.1f,"
        "\"mic_vad\":%s,\"mic_stream\":%s,\"mic_rec_state\":%u,"
        "\"spk_sd\":\"%s\",\"spk_vol\":%u,\"spk_busy\":%s,\"spk_buf_ms\":%lu,"
        "\"wifi_ok\":%s,\"tcp_ok\":%s,\"rssi\":%d,\"ip\":\"%s\","
        "\"i2c_ok\":%s,\"err_codes\":%u,\"uptime_ms\":%lu}\n",
        gSoilPct, gSoilAdc, gSoilMv,
        soilDryAdc, soilWetAdc, soilDryMv, soilWetMv,
        gTempC, gBmpTempC, gAirHum,
        gLux, gPressHpa, gAltitudeM,
        gTankOk ? "true" : "false",
        (xkcStable == HIGH) ? 1 : 0,
        pumpHwOn ? "true" : "false",
        (unsigned)pumpPwmPct,
        pumpPhaseStr(),
        (unsigned long)remMs,
        pumpModeStr(),
        thresholdPct,
        (unsigned)consecutiveCycles,
        (unsigned)pumpMaxCycles,
        (unsigned)dailyCycles,
        (unsigned long)runMs,
        rAdj, pAdj, gYaw, gTilt, poseStr(), gDynG,
        gAx, gAy, gAz, gGx, gGy, gGz,
        digitalRead(MPU_INT_PIN) ? 1 : 0,
        gEmotion.c_str(),
        gSleeping ? "SLEEPING" : "ACTIVE",
        gOledStreamMode ? "STREAM" : "AUTO",
        gIslandSync ? "true" : "false",
        gMicRms, gMicRms / 100.0f, gMicPeak, gMicDbfs, gMicDbfs,
        gMicVadNow ? "true" : "false",
        gMicStream ? "true" : "false",
        (unsigned)gMicRecState,
        spkSdStr(),
        (unsigned)gSpkVol,
        (gSpkToneActive || gSpkBusy) ? "true" : "false",
        (unsigned long)spkRingBufMs(),
        wifiOk ? "true" : "false",
        tcpOk ? "true" : "false",
        rssi,
        ipStr.c_str(),
        (hasAht20 || hasBmp280 || hasBh1750 || hasMpu) ? "true" : "false",
        (unsigned)gErrCodes,
        (unsigned long)millis()
    );
}

static void emitSystemInfo() {
    bool wifiOk = (WiFi.status() == WL_CONNECTED);
    String ipStr = wifiOk ? WiFi.localIP().toString() : String("0.0.0.0");
    String gwStr = wifiOk ? WiFi.gatewayIP().toString() : String("0.0.0.0");
    txPrintf(
        "ACK:{\"cmd\":\"INFO\",\"fw\":\"%s\",\"heap_free\":%u,\"psram_free\":%u,"
        "\"mic_buf_samples\":%u,\"tel_ms\":%lu,"
        "\"wifi\":{\"enabled\":%s,\"ssid\":\"%s\",\"ok\":%s,\"ip\":\"%s\",\"gw\":\"%s\",\"tcp_host\":\"%s\",\"tcp_port\":%u,\"tcp_ok\":%s},"
        "\"hw\":{\"oled1\":%s,\"oled1_addr\":\"0x%02X\",\"oled2\":%s,\"oled2_addr\":\"0x%02X\","
        "\"mpu\":%s,\"mpu_addr\":\"0x%02X\",\"mpu_bus\":%d,"
        "\"aht20\":%s,\"aht_bus\":%d,"
        "\"bmp280\":%s,\"bmp_addr\":\"0x%02X\",\"bmp_bus\":%d,"
        "\"bh1750\":%s,\"bh_addr\":\"0x%02X\",\"bh_bus\":%d,"
        "\"mic\":%s,\"spk_i2s\":%s,\"spk_sd\":\"%s\"},"
        "\"pins\":{\"i2c0\":[%d,%d],\"i2c1\":[%d,%d],\"mpu_int\":%d,"
        "\"mic\":[%d,%d,%d],\"spk\":[%d,%d,%d,%d],\"soil\":%d,\"xkc\":%d,\"pump\":%d,\"led\":%d}}\n",
        FW_VERSION,
        (unsigned)ESP.getFreeHeap(),
        (unsigned)ESP.getFreePsram(),
        (unsigned)gRecCapacity,
        (unsigned long)gTelIntervalMs,
        gWifiEnabled ? "true" : "false",
        jsonEscape(gWifiSsid).c_str(),
        wifiOk ? "true" : "false",
        ipStr.c_str(),
        gwStr.c_str(),
        jsonEscape(gTcpHost.length() ? gTcpHost : String("AUTO")).c_str(),
        (unsigned)gTcpPort,
        gTcpClient.connected() ? "true" : "false",
        hasOled1 ? "true" : "false", oled1Addr,
        hasOled2 ? "true" : "false", oled2Addr,
        hasMpu ? "true" : "false", mpuAddr, busIdOf(mpuBus),
        hasAht20 ? "true" : "false", busIdOf(ahtBus),
        hasBmp280 ? "true" : "false", bmpAddr, busIdOf(bmpBus),
        hasBh1750 ? "true" : "false", bhAddr, busIdOf(bhBus),
        hasMic ? "true" : "false",
        hasSpkI2s ? "true" : "false",
        spkSdStr(),
        I2C_SDA_PIN, I2C_SCL_PIN,
        OLED2_SDA_PIN, OLED2_SCL_PIN,
        MPU_INT_PIN,
        MIC_WS_PIN, MIC_SCK_PIN, MIC_SD_PIN,
        gSpkLrclkPin, gSpkBclkPin, gSpkDinPin, gSpkSdPin,
        SOIL_ADC_PIN, WATER_LEVEL_PIN, PUMP_RELAY_PIN, STATUS_LED_PIN
    );
}

static void emitI2cScan() {
    String out = "ACK:{\"cmd\":\"I2C_SCAN\",\"bus0\":[";
    bool first = true;
    for (uint8_t a = 1; a < 127; a++) {
        if (i2cProbe(Wire, a)) {
            if (!first) out += ',';
            first = false;
            char hex[8]; snprintf(hex, sizeof(hex), "\"0x%02X\"", a);
            out += hex;
        }
    }
    out += "],\"bus1\":[";
    first = true;
    for (uint8_t a = 1; a < 127; a++) {
        if (i2cProbe(Wire1, a)) {
            if (!first) out += ',';
            first = false;
            char hex[8]; snprintf(hex, sizeof(hex), "\"0x%02X\"", a);
            out += hex;
        }
    }
    out += "]}";
    txPrintln(out);
}

static void emitMicWave() {
    String out;
    out.reserve(300);
    out += "MIC_WAVE:{\"rms\":";
    out += String(gMicRms);
    out += ",\"peak\":";
    out += String(gMicPeak);
    out += ",\"vad\":";
    out += gMicVadNow ? "true" : "false";
    out += ",\"wave\":[";
    for (int i = 0; i < 64; i++) {
        if (i > 0) out += ',';
        out += String((int)gMicWave64[i]);
    }
    out += "]}";
    txPrintln(out);
}

// ============================================================================
// WI-FI STA + NON-BLOCKING TCP CLIENT (:9000 HOTSPOT BRIDGE)
// ============================================================================
static void handleCommand(const char* line, size_t len);

static void initWifi() {
    gTcpClient.stop();
    gWifiConnected = false;
    if (!gWifiEnabled || gWifiSsid.length() == 0) {
        WiFi.disconnect(true);
        WiFi.mode(WIFI_OFF);
        return;
    }
    WiFi.persistent(false);
    WiFi.mode(WIFI_STA);
    WiFi.setSleep(false);
    WiFi.setAutoReconnect(true);
    WiFi.begin(gWifiSsid.c_str(), gWifiPass.c_str());
    gLastWifiRetryMs = millis();
}

static void pollWifiAndTcp() {
    uint32_t now = millis();
    if (!gWifiEnabled || gWifiSsid.length() == 0) {
        if (gTcpClient.connected()) gTcpClient.stop();
        return;
    }

    bool curWifi = (WiFi.status() == WL_CONNECTED);
    if (curWifi && !gWifiConnected) {
        gWifiConnected = true;
        String msg = "Wi-Fi OK (" + WiFi.localIP().toString() + ", GW " + WiFi.gatewayIP().toString() + ")";
        emitEvent("WIFI_CONNECTED", jsonEscape(msg).c_str());
    } else if (!curWifi && gWifiConnected) {
        gWifiConnected = false;
        gTcpClient.stop();
        emitEvent("WIFI_LOST", "Mat ket noi Wi-Fi, giu USB Serial & thu ket noi lai");
    }

    if (!curWifi) {
        if (now - gLastWifiRetryMs >= 10000UL) {
            gLastWifiRetryMs = now;
            WiFi.reconnect();
        }
        return;
    }

    if (!gTcpClient.connected()) {
        if (now - gLastTcpRetryMs >= 3000UL) {
            gLastTcpRetryMs = now;
            String host = gTcpHost;
            host.trim();
            if (host.length() == 0 || host.equalsIgnoreCase("AUTO")) {
                IPAddress gw = WiFi.gatewayIP();
                if (gw != IPAddress(0, 0, 0, 0)) host = gw.toString();
            }
            if (host.length() > 0) {
                if (gTcpClient.connect(host.c_str(), gTcpPort, 200)) {
                    gTcpClient.setNoDelay(true);
                    String msg = "Ket noi A.Plant Desktop tai " + host + ":" + String(gTcpPort);
                    emitEvent("TCP_CONNECTED", jsonEscape(msg).c_str());
                    emitSystemInfo();
                    emitTelemetry();
                }
            }
        }
        return;
    }

    // Drain TCP downlink commands cleanly without blocking
    while (gTcpClient.connected() && gTcpClient.available()) {
        char c = (char)gTcpClient.read();
        if (c == '\r') continue;
        if (c == '\n') {
            gTcpRxBuf[gTcpRxLen] = '\0';
            if (gTcpRxLen > 0) handleCommand(gTcpRxBuf, gTcpRxLen);
            gTcpRxLen = 0;
        } else if (gTcpRxLen < RX_BUF_SIZE - 1) {
            gTcpRxBuf[gTcpRxLen++] = c;
        } else {
            gTcpRxLen = 0;
        }
    }
}

// ============================================================================
// COMMAND DISPATCHER (USB SERIAL + TCP SOCKET)
// ============================================================================
static void handleCommand(const char* line, size_t len) {
    if (len == 0) return;

    // --- Fast-path large Base64 payloads (no String allocation overhead) ---
    if (strncmp(line, "OLED_PAIR:", 10) == 0) {
        size_t n = base64Decode(line + 10, len - 10, b64DecodeTmp, 2048);
        if (n == 2048) {
            gOledStreamMode = true;
            memcpy(oledBuf1, b64DecodeTmp, 1024);
            memcpy(oledBuf2, b64DecodeTmp + 1024, 1024);
            if (!gSleeping && gOledPower) {
                if (hasOled1) oledFlush(Wire, oled1Addr, oledBuf1);
                if (hasOled2) oledFlush(Wire1, oled2Addr, oledBuf2);
            }
            txPrintln("ACK:{\"cmd\":\"OLED_PAIR\",\"ok\":true}");
        } else {
            txPrintf("ACK:{\"cmd\":\"OLED_PAIR\",\"ok\":false,\"len\":%u}\n", (unsigned)n);
        }
        return;
    }
    if (strncmp(line, "OLED_L:", 7) == 0) {
        size_t n = base64Decode(line + 7, len - 7, b64DecodeTmp, 1024);
        if (n == 1024) {
            gOledStreamMode = true;
            memcpy(oledBuf1, b64DecodeTmp, 1024);
            if (!gSleeping && gOledPower && hasOled1) oledFlush(Wire, oled1Addr, oledBuf1);
            txPrintln("ACK:{\"cmd\":\"OLED_L\",\"ok\":true}");
        } else {
            txPrintf("ACK:{\"cmd\":\"OLED_L\",\"ok\":false,\"len\":%u}\n", (unsigned)n);
        }
        return;
    }
    if (strncmp(line, "OLED_R:", 7) == 0) {
        size_t n = base64Decode(line + 7, len - 7, b64DecodeTmp, 1024);
        if (n == 1024) {
            gOledStreamMode = true;
            memcpy(oledBuf2, b64DecodeTmp, 1024);
            if (!gSleeping && gOledPower && hasOled2) oledFlush(Wire1, oled2Addr, oledBuf2);
            txPrintln("ACK:{\"cmd\":\"OLED_R\",\"ok\":true}");
        } else {
            txPrintf("ACK:{\"cmd\":\"OLED_R\",\"ok\":false,\"len\":%u}\n", (unsigned)n);
        }
        return;
    }
    if (strncmp(line, "SPK_PCM:", 8) == 0) {
        if (gSpkSdMode == SPK_SD_LOW) {
            txPrintln("ACK:{\"cmd\":\"SPK_PCM\",\"ok\":false,\"err\":\"SPK_SD_LOW\"}");
            return;
        }
        if (!ensureSpkI2s()) {
            txPrintln("ACK:{\"cmd\":\"SPK_PCM\",\"ok\":false,\"err\":\"I2S_INIT\"}");
            return;
        }
        size_t nBytes = base64Decode(line + 8, len - 8, b64DecodeTmp, 2048);
        size_t nSamples = nBytes / 2;
        size_t pushed = 0;
        if (nSamples > 0) {
            gSpkToneActive = false;
            const int16_t* mono = reinterpret_cast<const int16_t*>(b64DecodeTmp);
            pushed = spkRingPush(mono, nSamples);
        }
        txPrintf("ACK:{\"cmd\":\"SPK_PCM\",\"ok\":true,\"samples\":%u,\"buf_ms\":%lu}\n",
                 (unsigned)pushed, (unsigned long)spkRingBufMs());
        return;
    }

    // --- Short text commands ---
    String cmd(line);
    cmd.trim();

    // 1. System & Diagnostics
    if (cmd == "PING") {
        txPrintf("ACK:{\"cmd\":\"PING\",\"ok\":true,\"fw\":\"%s\"}\n", FW_VERSION);
    } else if (cmd == "INFO" || cmd == "STATUS") {
        emitSystemInfo();
    } else if (cmd == "I2C_SCAN") {
        emitI2cScan();
    } else if (cmd == "TEL_NOW") {
        emitTelemetry();
    } else if (cmd.startsWith("TEL_MS:")) {
        gTelIntervalMs = constrain((uint32_t)cmd.substring(7).toInt(), 100UL, 10000UL);
        txPrintf("ACK:{\"cmd\":\"TEL_MS\",\"val\":%lu}\n", (unsigned long)gTelIntervalMs);
    } else if (cmd.startsWith("LED:")) {
        String v = cmd.substring(4);
        if (v == "1" || v == "ON") { gLedMode = 1; digitalWrite(STATUS_LED_PIN, HIGH); }
        else if (v == "0" || v == "OFF") { gLedMode = 0; digitalWrite(STATUS_LED_PIN, LOW); }
        else { gLedMode = 2; }
        txPrintf("ACK:{\"cmd\":\"LED\",\"mode\":%u}\n", (unsigned)gLedMode);
    } else if (cmd == "REBOOT") {
        txPrintln("ACK:{\"cmd\":\"REBOOT\",\"ok\":true}");
        Serial.flush();
        delay(100);
        ESP.restart();
    } else if (cmd == "NVS_RESET") {
        gPrefs.clear();
        soilDryAdc = SOIL_DEFAULT_DRY_ADC;
        soilWetAdc = SOIL_DEFAULT_WET_ADC;
        soilDryMv  = soilAdcToEstMv(soilDryAdc);
        soilWetMv  = soilAdcToEstMv(soilWetAdc);
        thresholdPct = 35;
        pumpPulseDurMs = 3000;
        pumpSoakDurMs = 2000;
        pumpMaxCycles = 5;
        gAutoDarkSleep = true;
        gDarkLuxThr = 10.0f;
        gWakeSens = 60;
        gOledFlip1 = false;
        gOledFlip2 = false;
        rollOffset = 0.0f; pitchOffset = 0.0f;
        gWifiEnabled = true;
        gWifiSsid = DEFAULT_WIFI_SSID;
        gWifiPass = DEFAULT_WIFI_PASS;
        gTcpHost  = DEFAULT_TCP_HOST;
        gTcpPort  = DEFAULT_TCP_PORT;
        recomputeSoilPct();
        initWifi();
        txPrintf("ACK:{\"cmd\":\"NVS_RESET\",\"ok\":true,\"dry_adc\":%d,\"wet_adc\":%d}\n", soilDryAdc, soilWetAdc);
        emitTelemetry();

    // 1B. Wi-Fi & Hotspot TCP Bridge
    } else if (cmd.startsWith("WIFI_CFG:")) {
        // Format: WIFI_CFG:<ssid>|<pass>|<host>|<port>
        String payload = cmd.substring(9);
        int p1 = payload.indexOf('|');
        int p2 = (p1 >= 0) ? payload.indexOf('|', p1 + 1) : -1;
        int p3 = (p2 >= 0) ? payload.indexOf('|', p2 + 1) : -1;
        if (p1 >= 0) {
            gWifiSsid = payload.substring(0, p1);
            gWifiSsid.trim();
            if (p2 >= 0) {
                gWifiPass = payload.substring(p1 + 1, p2);
                if (p3 >= 0) {
                    gTcpHost = payload.substring(p2 + 1, p3);
                    int portVal = payload.substring(p3 + 1).toInt();
                    if (portVal >= 1024 && portVal <= 65535) gTcpPort = (uint16_t)portVal;
                } else {
                    gTcpHost = payload.substring(p2 + 1);
                }
            } else {
                gWifiPass = payload.substring(p1 + 1);
            }
            gTcpHost.trim();
            if (gTcpHost.equalsIgnoreCase("AUTO")) gTcpHost = "";
            gWifiEnabled = (gWifiSsid.length() > 0);
            gPrefs.putBool("wEn", gWifiEnabled);
            gPrefs.putString("ssid", gWifiSsid);
            gPrefs.putString("pass", gWifiPass);
            gPrefs.putString("tcpHost", gTcpHost);
            gPrefs.putUShort("tcpPort", gTcpPort);
            initWifi();
            txPrintf("ACK:{\"cmd\":\"WIFI_CFG\",\"ok\":true,\"ssid\":\"%s\",\"host\":\"%s\",\"port\":%u}\n",
                     jsonEscape(gWifiSsid).c_str(),
                     jsonEscape(gTcpHost.length() ? gTcpHost : String("AUTO")).c_str(),
                     (unsigned)gTcpPort);
        } else {
            txPrintln("ACK:{\"cmd\":\"WIFI_CFG\",\"ok\":false,\"err\":\"BAD_FORMAT\"}");
        }
    } else if (cmd.startsWith("WIFI_ENABLE:")) {
        gWifiEnabled = (cmd.substring(12).toInt() != 0);
        gPrefs.putBool("wEn", gWifiEnabled);
        initWifi();
        txPrintf("ACK:{\"cmd\":\"WIFI_ENABLE\",\"val\":%s}\n", gWifiEnabled ? "true" : "false");
    } else if (cmd == "WIFI_RECONNECT") {
        initWifi();
        txPrintln("ACK:{\"cmd\":\"WIFI_RECONNECT\",\"ok\":true}");
    } else if (cmd == "WIFI_STATUS") {
        bool wOk = (WiFi.status() == WL_CONNECTED);
        txPrintf("ACK:{\"cmd\":\"WIFI_STATUS\",\"enabled\":%s,\"ssid\":\"%s\",\"ok\":%s,\"ip\":\"%s\",\"gw\":\"%s\",\"tcp_ok\":%s,\"rssi\":%d}\n",
                 gWifiEnabled ? "true" : "false",
                 jsonEscape(gWifiSsid).c_str(),
                 wOk ? "true" : "false",
                 (wOk ? WiFi.localIP().toString() : String("0.0.0.0")).c_str(),
                 (wOk ? WiFi.gatewayIP().toString() : String("0.0.0.0")).c_str(),
                 gTcpClient.connected() ? "true" : "false",
                 wOk ? (int)WiFi.RSSI() : -99);

    // 2. Watering & Pump Control
    } else if (cmd.startsWith("WATER:")) {
        float sec = cmd.substring(6).toFloat();
        uint32_t durMs = (sec > 0.1f) ? (uint32_t)(sec * 1000.0f) : pumpPulseDurMs;
        bool wasLocked = (!gTankOk || gTiltCritical || gSoilPct >= 80.0f || consecutiveCycles >= pumpMaxCycles);
        startWaterPulse(durMs);
        if (wasLocked) {
            txPrintln("ACK:{\"cmd\":\"WATER\",\"ok\":false,\"err\":\"LOCKED\"}");
        } else {
            txPrintf("ACK:{\"cmd\":\"WATER\",\"ok\":true,\"ms\":%lu}\n", (unsigned long)pumpPulseDurMs);
        }
    } else if (cmd.startsWith("WATER_CFG:")) {
        // Format: WATER_CFG:<pulse_ms>:<soak_ms>:<max_cycles>
        String payload = cmd.substring(10);
        int c1 = payload.indexOf(':');
        int c2 = (c1 > 0) ? payload.indexOf(':', c1 + 1) : -1;
        if (c1 > 0) {
            pumpPulseDurMs = constrain((uint32_t)payload.substring(0, c1).toInt(), 500UL, 15000UL);
            if (c2 > c1) {
                pumpSoakDurMs = constrain((uint32_t)payload.substring(c1 + 1, c2).toInt(), 500UL, 10000UL);
                pumpMaxCycles = (uint8_t)constrain(payload.substring(c2 + 1).toInt(), 1, 10);
            } else {
                pumpSoakDurMs = constrain((uint32_t)payload.substring(c1 + 1).toInt(), 500UL, 10000UL);
            }
            gPrefs.putUInt("pulseMs", pumpPulseDurMs);
            gPrefs.putUInt("soakMs", pumpSoakDurMs);
            gPrefs.putUChar("maxCyc", pumpMaxCycles);
            txPrintf("ACK:{\"cmd\":\"WATER_CFG\",\"ok\":true,\"pulse_ms\":%lu,\"soak_ms\":%lu,\"max_cycles\":%u}\n",
                     (unsigned long)pumpPulseDurMs, (unsigned long)pumpSoakDurMs, (unsigned)pumpMaxCycles);
        } else {
            txPrintln("ACK:{\"cmd\":\"WATER_CFG\",\"ok\":false}");
        }
    } else if (cmd.startsWith("PULSE_MS:")) {
        pumpPulseDurMs = constrain((uint32_t)cmd.substring(9).toInt(), 500UL, 15000UL);
        gPrefs.putUInt("pulseMs", pumpPulseDurMs);
        txPrintf("ACK:{\"cmd\":\"PULSE_MS\",\"val\":%lu}\n", (unsigned long)pumpPulseDurMs);
    } else if (cmd.startsWith("SOAK_MS:")) {
        pumpSoakDurMs = constrain((uint32_t)cmd.substring(8).toInt(), 500UL, 10000UL);
        gPrefs.putUInt("soakMs", pumpSoakDurMs);
        txPrintf("ACK:{\"cmd\":\"SOAK_MS\",\"val\":%lu}\n", (unsigned long)pumpSoakDurMs);
    } else if (cmd.startsWith("MAX_CYCLES:")) {
        pumpMaxCycles = (uint8_t)constrain(cmd.substring(11).toInt(), 1, 10);
        gPrefs.putUChar("maxCyc", pumpMaxCycles);
        txPrintf("ACK:{\"cmd\":\"MAX_CYCLES\",\"val\":%u}\n", (unsigned)pumpMaxCycles);
    } else if (cmd == "ESTOP" || cmd == "PUMP:OFF") {
        if (cmd == "ESTOP") {
            emergencyStopPump();
            txPrintln("ACK:{\"cmd\":\"ESTOP\",\"ok\":true}");
        } else {
            applyPumpHardware(false);
            pumpPhase = PUMP_IDLE;
            pumpDirectEndMs = 0;
            emitEvent("PUMP_STOP", "Tat bom truc tiep");
            txPrintln("ACK:{\"cmd\":\"PUMP_OFF\",\"ok\":true}");
        }
    } else if (cmd == "PUMP:ON" || cmd == "PUMP:FORCE_ON") {
        bool force = (cmd == "PUMP:FORCE_ON");
        if (!force && ((!gTankOk && pumpMode != PMODE_MANUAL) || gTiltCritical)) {
            emitEvent(!gTankOk ? "TANK_EMPTY" : "CRITICAL_TILT", "Chan bat bom do khoa an toan!");
            txPrintln("ACK:{\"cmd\":\"PUMP_ON\",\"ok\":false,\"err\":\"SAFETY_LOCK\"}");
        } else {
            pumpPhase = PUMP_DIRECT;
            pumpDirectEndMs = 0;
            applyPumpHardware(true);
            emitEvent("PUMP_START", "Bat bom truc tiep");
            txPrintln("ACK:{\"cmd\":\"PUMP_ON\",\"ok\":true}");
        }
    } else if (cmd.startsWith("PUMP:PULSE:")) {
        uint32_t ms = constrain((uint32_t)cmd.substring(11).toInt(), 100UL, 60000UL);
        if ((!gTankOk && pumpMode != PMODE_MANUAL) || gTiltCritical) {
            emitEvent(!gTankOk ? "TANK_EMPTY" : "CRITICAL_TILT", "Chan xung bom do khoa an toan!");
            txPrintln("ACK:{\"cmd\":\"PUMP_PULSE\",\"ok\":false,\"err\":\"SAFETY_LOCK\"}");
        } else {
            pumpPhase = PUMP_DIRECT;
            pumpDirectEndMs = millis() + ms;
            applyPumpHardware(true);
            emitEvent("PUMP_START", "Bat bom xung truc tiep");
            txPrintf("ACK:{\"cmd\":\"PUMP_PULSE\",\"ok\":true,\"ms\":%lu}\n", (unsigned long)ms);
        }
    } else if (cmd.startsWith("PUMP:PWM:")) {
        pumpPwmPct = (uint8_t)constrain(cmd.substring(9).toInt(), 0, 100);
        applyPumpHardware(pumpHwOn);
        txPrintf("ACK:{\"cmd\":\"PUMP_PWM\",\"val\":%u}\n", (unsigned)pumpPwmPct);
    } else if (cmd.startsWith("PUMP:ACTIVE_HIGH:")) {
        pumpActiveHigh = (cmd.substring(17).toInt() != 0);
        applyPumpHardware(pumpHwOn);
        txPrintf("ACK:{\"cmd\":\"PUMP_ACTIVE_HIGH\",\"val\":%s}\n", pumpActiveHigh ? "true" : "false");
    } else if (cmd.startsWith("SAFETY:MAX_RUN:")) {
        pumpMaxRunSec = (uint32_t)constrain(cmd.substring(15).toInt(), 0, 3600);
        txPrintf("ACK:{\"cmd\":\"SAFETY_MAX_RUN\",\"sec\":%lu}\n", (unsigned long)pumpMaxRunSec);
    } else if (cmd == "WATER_RESET") {
        consecutiveCycles = 0;
        gErrCodes &= ~ERR_WATER_FAULT;
        txPrintln("ACK:{\"cmd\":\"WATER_RESET\",\"ok\":true}");
    } else if (cmd == "MODE:AUTO") {
        pumpMode = PMODE_AUTO;
        txPrintln("ACK:{\"cmd\":\"MODE\",\"val\":\"AUTO\"}");
    } else if (cmd == "MODE:MANUAL") {
        pumpMode = PMODE_MANUAL;
        txPrintln("ACK:{\"cmd\":\"MODE\",\"val\":\"MANUAL\"}");
    } else if (cmd == "MODE:PROTECT") {
        pumpMode = PMODE_PROTECT;
        txPrintln("ACK:{\"cmd\":\"MODE\",\"val\":\"PROTECT\"}");
    } else if (cmd.startsWith("THRESH:")) {
        thresholdPct = constrain(cmd.substring(7).toInt(), 10, 80);
        gPrefs.putInt("thr", thresholdPct);
        txPrintf("ACK:{\"cmd\":\"THRESH\",\"val\":%d}\n", thresholdPct);
    } else if (cmd.startsWith("XKC:ACTIVE_LOW:")) {
        xkcActiveLow = (cmd.substring(15).toInt() != 0);
        gTankOk = xkcActiveLow ? (xkcStable == LOW) : (xkcStable == HIGH);
        txPrintf("ACK:{\"cmd\":\"XKC_ACTIVE_LOW\",\"val\":%s}\n", xkcActiveLow ? "true" : "false");
    } else if (cmd.startsWith("XKC:PULLUP:")) {
        xkcPullup = (cmd.substring(11).toInt() != 0);
        pinMode(WATER_LEVEL_PIN, xkcPullup ? INPUT_PULLUP : INPUT);
        txPrintf("ACK:{\"cmd\":\"XKC_PULLUP\",\"val\":%s}\n", xkcPullup ? "true" : "false");
    } else if (cmd.startsWith("XKC:DEBOUNCE:")) {
        xkcDebounceMs = (uint32_t)constrain(cmd.substring(13).toInt(), 0, 5000);
        txPrintf("ACK:{\"cmd\":\"XKC_DEBOUNCE\",\"ms\":%lu}\n", (unsigned long)xkcDebounceMs);

    // 3. Calibration (Saved to NVS)
    } else if (cmd == "CAL_DRY" || cmd.startsWith("CAL_DRY:")) {
        if (cmd.startsWith("CAL_DRY:")) {
            soilDryAdc = constrain(cmd.substring(8).toInt(), 0, 4095);
            soilDryMv  = soilAdcToEstMv(soilDryAdc);
        } else {
            sampleSoilSensor();
            soilDryAdc = gSoilAdc;
            soilDryMv  = gSoilMv;
        }
        gPrefs.putInt("dry", soilDryAdc);
        gPrefs.putInt("dryMv", soilDryMv);
        recomputeSoilPct();
        int span = soilDryAdc - soilWetAdc;
        bool valid = (span >= SOIL_MIN_SPAN_ADC);
        txPrintf(
            "ACK:{\"cmd\":\"CAL_DRY\",\"ok\":true,\"adc\":%d,\"mv\":%d,"
            "\"dry_adc\":%d,\"wet_adc\":%d,\"dry_mv\":%d,\"wet_mv\":%d,"
            "\"span\":%d,\"valid\":%s,\"soil_pct\":%.1f}\n",
            soilDryAdc, soilDryMv, soilDryAdc, soilWetAdc, soilDryMv, soilWetMv,
            span, valid ? "true" : "false", gSoilPct
        );
        emitTelemetry();
    } else if (cmd == "CAL_WET" || cmd.startsWith("CAL_WET:")) {
        if (cmd.startsWith("CAL_WET:")) {
            soilWetAdc = constrain(cmd.substring(8).toInt(), 0, 4095);
            soilWetMv  = soilAdcToEstMv(soilWetAdc);
        } else {
            sampleSoilSensor();
            soilWetAdc = gSoilAdc;
            soilWetMv  = gSoilMv;
        }
        gPrefs.putInt("wet", soilWetAdc);
        gPrefs.putInt("wetMv", soilWetMv);
        recomputeSoilPct();
        int span = soilDryAdc - soilWetAdc;
        bool valid = (span >= SOIL_MIN_SPAN_ADC);
        txPrintf(
            "ACK:{\"cmd\":\"CAL_WET\",\"ok\":true,\"adc\":%d,\"mv\":%d,"
            "\"dry_adc\":%d,\"wet_adc\":%d,\"dry_mv\":%d,\"wet_mv\":%d,"
            "\"span\":%d,\"valid\":%s,\"soil_pct\":%.1f}\n",
            soilWetAdc, soilWetMv, soilDryAdc, soilWetAdc, soilDryMv, soilWetMv,
            span, valid ? "true" : "false", gSoilPct
        );
        emitTelemetry();
    } else if (cmd.startsWith("CAL_SOIL:")) {
        int sep = cmd.indexOf(':', 9);
        if (sep > 9) {
            int newDry = constrain(cmd.substring(9, sep).toInt(), 0, 4095);
            int newWet = constrain(cmd.substring(sep + 1).toInt(), 0, 4095);
            int span = newDry - newWet;
            if (span >= SOIL_MIN_SPAN_ADC) {
                soilDryAdc = newDry;
                soilWetAdc = newWet;
                soilDryMv  = soilAdcToEstMv(soilDryAdc);
                soilWetMv  = soilAdcToEstMv(soilWetAdc);
                gPrefs.putInt("dry", soilDryAdc);
                gPrefs.putInt("wet", soilWetAdc);
                gPrefs.putInt("dryMv", soilDryMv);
                gPrefs.putInt("wetMv", soilWetMv);
                recomputeSoilPct();
                txPrintf(
                    "ACK:{\"cmd\":\"CAL_SOIL\",\"ok\":true,\"dry_adc\":%d,\"wet_adc\":%d,"
                    "\"dry_mv\":%d,\"wet_mv\":%d,\"span\":%d,\"valid\":true,\"soil_pct\":%.1f}\n",
                    soilDryAdc, soilWetAdc, soilDryMv, soilWetMv, span, gSoilPct
                );
                emitTelemetry();
            } else {
                txPrintf(
                    "ACK:{\"cmd\":\"CAL_SOIL\",\"ok\":false,\"err\":\"INVALID_SPAN\","
                    "\"dry_adc\":%d,\"wet_adc\":%d,\"span\":%d}\n",
                    newDry, newWet, span
                );
            }
        } else {
            txPrintln("ACK:{\"cmd\":\"CAL_SOIL\",\"ok\":false,\"err\":\"BAD_FORMAT\"}");
        }
    } else if (cmd == "CAL_SOIL_RESET") {
        soilDryAdc = SOIL_DEFAULT_DRY_ADC;
        soilWetAdc = SOIL_DEFAULT_WET_ADC;
        soilDryMv  = soilAdcToEstMv(soilDryAdc);
        soilWetMv  = soilAdcToEstMv(soilWetAdc);
        gPrefs.putInt("dry", soilDryAdc);
        gPrefs.putInt("wet", soilWetAdc);
        gPrefs.putInt("dryMv", soilDryMv);
        gPrefs.putInt("wetMv", soilWetMv);
        recomputeSoilPct();
        txPrintf(
            "ACK:{\"cmd\":\"CAL_SOIL_RESET\",\"ok\":true,\"dry_adc\":%d,\"wet_adc\":%d,"
            "\"dry_mv\":%d,\"wet_mv\":%d,\"span\":%d,\"soil_pct\":%.1f}\n",
            soilDryAdc, soilWetAdc, soilDryMv, soilWetMv, soilDryAdc - soilWetAdc, gSoilPct
        );
        emitTelemetry();
    } else if (cmd == "CAL_MPU") {
        // Multi-sample quick gyro/angle calibration (~48ms), waking MPU first if needed
        if (!hasMpu || !mpuBus) {
            if (i2cAutoFind(0x68, 0x69, mpuBus, mpuAddr)) {
                hasMpu = true;
            }
        }
        int okCount = 0;
        float sgx = 0.0f, sgy = 0.0f, sgz = 0.0f, sr = 0.0f, sp = 0.0f;
        if (hasMpu && mpuBus) {
            configureMpu6050Regs();
            delay(25);
            const int N = 24;
            for (int i = 0; i < N; i++) {
                float ax, ay, az, gxRaw, gyRaw, gzRaw, accelMag;
                if (readMpuSample(ax, ay, az, gxRaw, gyRaw, gzRaw, accelMag)) {
                    if (accelMag > 0.5f && accelMag < 1.5f) {
                        sgx += gxRaw;
                        sgy += gyRaw;
                        sgz += gzRaw;
                        sr  += atan2f(ay, az) * 57.2957795f;
                        sp  += atan2f(-ax, sqrtf(ay * ay + az * az)) * 57.2957795f;
                        okCount++;
                    }
                }
                delay(2);
            }
        }
        if (okCount >= 8) {
            gxBias = sgx / okCount;
            gyBias = sgy / okCount;
            gzBias = sgz / okCount;
            gRoll  = wrapDeg180(sr / okCount);
            gPitch = wrapDeg180(sp / okCount);
            rollOffset  = gRoll;
            pitchOffset = gPitch;
            gTilt = 0.0f;
            gDynG = 0.0f;
            gTiltCritical = false;
            mpuAngleSeeded = true;
            mpuBadFrames = 0;
            lastMpuMs = millis();
            gErrCodes &= ~ERR_MPU_FAULT;
            gPrefs.putFloat("rOff", rollOffset);
            gPrefs.putFloat("pOff", pitchOffset);
            gPrefs.putFloat("gxB", gxBias);
            gPrefs.putFloat("gyB", gyBias);
            gPrefs.putFloat("gzB", gzBias);
            txPrintf("ACK:{\"cmd\":\"CAL_MPU\",\"ok\":true,\"roll_off\":%.2f,\"pitch_off\":%.2f,\"samples\":%d}\n",
                     rollOffset, pitchOffset, okCount);
            emitTelemetry();
        } else {
            txPrintf("ACK:{\"cmd\":\"CAL_MPU\",\"ok\":false,\"err\":\"MPU_NO_VALID_SAMPLES\",\"samples\":%d}\n", okCount);
        }
    } else if (cmd == "CAL_MPU_CLEAR") {
        rollOffset = 0.0f; pitchOffset = 0.0f;
        gxBias = 0.0f; gyBias = 0.0f; gzBias = 0.0f;
        gPrefs.putFloat("rOff", 0.0f);
        gPrefs.putFloat("pOff", 0.0f);
        gPrefs.putFloat("gxB", 0.0f);
        gPrefs.putFloat("gyB", 0.0f);
        gPrefs.putFloat("gzB", 0.0f);
        txPrintln("ACK:{\"cmd\":\"CAL_MPU_CLEAR\",\"ok\":true}");
    } else if (cmd == "YAW_RESET") {
        gYaw = 0.0f;
        txPrintln("ACK:{\"cmd\":\"YAW_RESET\",\"ok\":true}");

    // 4. OLED, Sleep/Wake & Pet Expression
    } else if (cmd == "OLED_MODE:AUTO" || cmd == "OLED_MODE:NORMAL") {
        gOledStreamMode = false;
        oledApplyHwPower(gOledPower && !gSleeping);
        txPrintln("ACK:{\"cmd\":\"OLED_MODE\",\"val\":\"AUTO\"}");
    } else if (cmd == "OLED_MODE:STREAM") {
        gOledStreamMode = true;
        oledApplyHwPower(gOledPower && !gSleeping);
        txPrintln("ACK:{\"cmd\":\"OLED_MODE\",\"val\":\"STREAM\"}");
    } else if (cmd == "OLED_CLEAR" || cmd == "OLED_MODE:CLEAR") {
        gOledStreamMode = true;
        memset(oledBuf1, 0, 1024);
        memset(oledBuf2, 0, 1024);
        if (hasOled1) oledFlush(Wire, oled1Addr, oledBuf1);
        if (hasOled2) oledFlush(Wire1, oled2Addr, oledBuf2);
        txPrintln("ACK:{\"cmd\":\"OLED_CLEAR\",\"ok\":true}");
    } else if (cmd == "OLED_TEST" || cmd == "OLED_MODE:TEST") {
        gOledStreamMode = true;
        oledApplyHwPower(gOledPower && !gSleeping);
        drawOledTestPattern(oledBuf1, true);
        drawOledTestPattern(oledBuf2, false);
        if (!gSleeping && gOledPower) {
            if (hasOled1) oledFlush(Wire, oled1Addr, oledBuf1);
            if (hasOled2) oledFlush(Wire1, oled2Addr, oledBuf2);
        }
        txPrintln("ACK:{\"cmd\":\"OLED_TEST\",\"ok\":true}");
    } else if (cmd.startsWith("OLED_CONTRAST:")) {
        gOledContrast = (uint8_t)constrain(cmd.substring(14).toInt(), 0, 255);
        if (hasOled1) { oledCmd(Wire, oled1Addr, 0x81); oledCmd(Wire, oled1Addr, gOledContrast); }
        if (hasOled2) { oledCmd(Wire1, oled2Addr, 0x81); oledCmd(Wire1, oled2Addr, gOledContrast); }
        txPrintf("ACK:{\"cmd\":\"OLED_CONTRAST\",\"val\":%u}\n", (unsigned)gOledContrast);
    } else if (cmd.startsWith("OLED_BRIGHT:")) {
        int pct = constrain(cmd.substring(12).toInt(), 1, 100);
        gOledContrast = (uint8_t)constrain((pct * 255 + 50) / 100, 1, 255);
        if (hasOled1) { oledCmd(Wire, oled1Addr, 0x81); oledCmd(Wire, oled1Addr, gOledContrast); }
        if (hasOled2) { oledCmd(Wire1, oled2Addr, 0x81); oledCmd(Wire1, oled2Addr, gOledContrast); }
        txPrintf("ACK:{\"cmd\":\"OLED_CONTRAST\",\"val\":%u}\n", (unsigned)gOledContrast);
    } else if (cmd.startsWith("OLED_INVERT:") || cmd.startsWith("OLED_INV:")) {
        int off = cmd.startsWith("OLED_INVERT:") ? 12 : 9;
        gOledInvert = (cmd.substring(off).toInt() != 0);
        uint8_t c = gOledInvert ? 0xA7 : 0xA6;
        if (hasOled1) oledCmd(Wire, oled1Addr, c);
        if (hasOled2) oledCmd(Wire1, oled2Addr, c);
        txPrintf("ACK:{\"cmd\":\"OLED_INVERT\",\"val\":%s}\n", gOledInvert ? "true" : "false");
    } else if (cmd.startsWith("OLED_POWER:")) {
        gOledPower = (cmd.substring(11).toInt() != 0);
        oledApplyHwPower(gOledPower && !gSleeping);
        txPrintf("ACK:{\"cmd\":\"OLED_POWER\",\"val\":%s}\n", gOledPower ? "true" : "false");
    } else if (cmd.startsWith("OLED_FLIP:")) {
        int sep = cmd.indexOf(':', 10);
        if (sep > 10) {
            gOledFlip1 = (cmd.substring(10, sep).toInt() != 0);
            gOledFlip2 = (cmd.substring(sep + 1).toInt() != 0);
            gPrefs.putBool("flip1", gOledFlip1);
            gPrefs.putBool("flip2", gOledFlip2);
            if (hasOled1) oledApplyFlip(Wire, oled1Addr, gOledFlip1);
            if (hasOled2) oledApplyFlip(Wire1, oled2Addr, gOledFlip2);
            txPrintf("ACK:{\"cmd\":\"OLED_FLIP\",\"l\":%s,\"r\":%s}\n",
                     gOledFlip1 ? "true" : "false", gOledFlip2 ? "true" : "false");
        }
    } else if (cmd.startsWith("OLED_ROT:")) {
        int sep = cmd.indexOf(':', 9);
        if (sep > 9) {
            int rotL = cmd.substring(9, sep).toInt();
            int rotR = cmd.substring(sep + 1).toInt();
            gOledFlip1 = (rotL == 270 || rotL == 180);
            gOledFlip2 = (rotR == 90 || rotR == 180);
            gPrefs.putBool("flip1", gOledFlip1);
            gPrefs.putBool("flip2", gOledFlip2);
            if (hasOled1) oledApplyFlip(Wire, oled1Addr, gOledFlip1);
            if (hasOled2) oledApplyFlip(Wire1, oled2Addr, gOledFlip2);
            txPrintf("ACK:{\"cmd\":\"OLED_FLIP\",\"l\":%s,\"r\":%s}\n",
                     gOledFlip1 ? "true" : "false", gOledFlip2 ? "true" : "false");
        }
    } else if (cmd == "ISLAND_SYNC:ON") {
        gIslandSync = true;
        txPrintln("ACK:{\"cmd\":\"ISLAND_SYNC\",\"on\":true}");
    } else if (cmd == "ISLAND_SYNC:OFF") {
        gIslandSync = false;
        txPrintln("ACK:{\"cmd\":\"ISLAND_SYNC\",\"on\":false}");
    } else if (cmd == "SLEEP") {
        enterSleepState("Da chuyen sang che do ngu");
    } else if (cmd == "WAKE") {
        exitSleepState("Da danh thuc");
    } else if (cmd.startsWith("SLEEP_CFG:")) {
        // Format: SLEEP_CFG:<auto_dark_0_1>:<dark_lux>:<wake_sens>
        String payload = cmd.substring(10);
        int c1 = payload.indexOf(':');
        int c2 = (c1 > 0) ? payload.indexOf(':', c1 + 1) : -1;
        if (c1 > 0 && c2 > c1) {
            gAutoDarkSleep = (payload.substring(0, c1).toInt() != 0);
            gDarkLuxThr    = constrain(payload.substring(c1 + 1, c2).toFloat(), 1.0f, 100.0f);
            gWakeSens      = (uint8_t)constrain(payload.substring(c2 + 1).toInt(), 10, 100);
            gPrefs.putBool("darkSlp", gAutoDarkSleep);
            gPrefs.putFloat("darkLux", gDarkLuxThr);
            gPrefs.putUChar("wakeSens", gWakeSens);
            txPrintf("ACK:{\"cmd\":\"SLEEP_CFG\",\"auto_dark\":%s,\"lux\":%.1f,\"wake_sens\":%u}\n",
                     gAutoDarkSleep ? "true" : "false", gDarkLuxThr, (unsigned)gWakeSens);
        } else {
            txPrintln("ACK:{\"cmd\":\"SLEEP_CFG\",\"ok\":false}");
        }
    } else if (cmd.startsWith("EMO:")) {
        gEmoOverride = cmd.substring(4);
        gEmoOverride.trim();
        gOledStreamMode = false;
    } else if (cmd.startsWith("LIP:")) {
        gLipLevel = constrain(cmd.substring(4).toInt(), 0, 100);
        lastLipMs = millis();

    // 5. Microphone INMP441
    } else if (cmd == "MIC_STREAM:ON") {
        gMicStream = true;
        txPrintln("ACK:{\"cmd\":\"MIC_STREAM\",\"on\":true}");
    } else if (cmd == "MIC_STREAM:OFF") {
        gMicStream = false;
        if (gMicRecState == MIC_VAD_REC) { gMicRecState = MIC_IDLE; gRecLen = 0; }
        txPrintln("ACK:{\"cmd\":\"MIC_STREAM\",\"on\":false}");
    } else if (cmd == "MIC_RAW:ON") {
        gMicRawStream = true;
        txPrintln("ACK:{\"cmd\":\"MIC_RAW\",\"on\":true}");
    } else if (cmd == "MIC_RAW:OFF") {
        gMicRawStream = false;
        txPrintln("ACK:{\"cmd\":\"MIC_RAW\",\"on\":false}");
    } else if (cmd == "MIC_WAVE:ON") {
        gMicWaveStream = true;
        txPrintln("ACK:{\"cmd\":\"MIC_WAVE\",\"on\":true}");
    } else if (cmd == "MIC_WAVE:OFF") {
        gMicWaveStream = false;
        txPrintln("ACK:{\"cmd\":\"MIC_WAVE\",\"on\":false}");
    } else if (cmd.startsWith("MIC_REC:")) {
        float sec = constrain(cmd.substring(8).toFloat(), 0.5f, (float)gRecCapacity / (float)MIC_SAMPLE_RATE);
        if (gRecBuf && gRecCapacity > 0) {
            gRecTarget   = min(gRecCapacity, (size_t)(sec * MIC_SAMPLE_RATE));
            gRecLen      = 0;
            gMicRecState = MIC_FIXED_REC;
            emitEvent("REC_START", "Bat dau thu am co dinh");
            txPrintf("ACK:{\"cmd\":\"MIC_REC\",\"ok\":true,\"sec\":%.1f}\n", sec);
        } else {
            txPrintln("ACK:{\"cmd\":\"MIC_REC\",\"ok\":false,\"err\":\"NO_BUF\"}");
        }
    } else if (cmd == "MIC_STOP") {
        gMicRecState = MIC_IDLE;
        gRecLen = 0;
        gMicStream = false;
        gMicRawStream = false;
        txPrintln("ACK:{\"cmd\":\"MIC_STOP\",\"ok\":true}");
    } else if (cmd.startsWith("MIC_GAIN:")) {
        gMicGain = constrain(cmd.substring(9).toFloat(), 0.2f, 12.0f);
        txPrintf("ACK:{\"cmd\":\"MIC_GAIN\",\"val\":%.2f}\n", gMicGain);
    } else if (cmd.startsWith("MIC_THR:")) {
        gMicVadThr = constrain(cmd.substring(8).toFloat(), 1.0f, 60.0f);
        txPrintf("ACK:{\"cmd\":\"MIC_THR\",\"val\":%.1f}\n", gMicVadThr);
    } else if (cmd.startsWith("MIC_CHAN:")) {
        String c = cmd.substring(9);
        if (c == "LEFT") gMicChanMode = 1;
        else if (c == "RIGHT") gMicChanMode = 2;
        else gMicChanMode = 0;
        txPrintf("ACK:{\"cmd\":\"MIC_CHAN\",\"mode\":%u}\n", (unsigned)gMicChanMode);

    // 6. Speaker MAX98357A (I2S_NUM_1 TX + PSRAM Ring Buffer)
    } else if (cmd.startsWith("SPK_SD:")) {
        String v = cmd.substring(7);
        if (v == "HIGH") {
            applySpkSdMode(SPK_SD_HIGH);
            ensureSpkI2s();
        } else if (v == "FLOAT") {
            applySpkSdMode(SPK_SD_FLOAT);
            ensureSpkI2s();
        } else {
            gSpkToneActive = false;
            spkRingClear();
            applySpkSdMode(SPK_SD_LOW);
            deinitSpkI2s();
        }
        txPrintf("ACK:{\"cmd\":\"SPK_SD\",\"val\":\"%s\",\"i2s\":%s}\n", spkSdStr(), hasSpkI2s ? "true" : "false");
    } else if (cmd.startsWith("SPK_VOL:")) {
        gSpkVol = (uint8_t)constrain(cmd.substring(8).toInt(), 0, 100);
        txPrintf("ACK:{\"cmd\":\"SPK_VOL\",\"val\":%u}\n", (unsigned)gSpkVol);
    } else if (cmd.startsWith("SPK_BUF_MS:")) {
        gSpkPrebufMs = (uint16_t)constrain(cmd.substring(11).toInt(), 50, 500);
        txPrintf("ACK:{\"cmd\":\"SPK_BUF_MS\",\"val\":%u}\n", (unsigned)gSpkPrebufMs);
    } else if (cmd.startsWith("SPK_CH:")) {
        String c = cmd.substring(7);
        if (c == "LEFT") gSpkOutChan = SPK_CH_LEFT;
        else if (c == "RIGHT") gSpkOutChan = SPK_CH_RIGHT;
        else gSpkOutChan = SPK_CH_BOTH;
        txPrintf("ACK:{\"cmd\":\"SPK_CH\",\"val\":\"%s\"}\n",
                 gSpkOutChan == SPK_CH_LEFT ? "LEFT" : (gSpkOutChan == SPK_CH_RIGHT ? "RIGHT" : "BOTH"));
    } else if (cmd.startsWith("SPK_RATE:")) {
        uint32_t r = (uint32_t)cmd.substring(9).toInt();
        if (r == 8000 || r == 16000 || r == 22050 || r == 24000 || r == 32000 || r == 44100 || r == 48000) {
            gSpkRate = r;
            spkRingClear();
            if (hasSpkI2s) { deinitSpkI2s(); ensureSpkI2s(); }
            txPrintf("ACK:{\"cmd\":\"SPK_RATE\",\"val\":%lu}\n", (unsigned long)gSpkRate);
        } else {
            txPrintln("ACK:{\"cmd\":\"SPK_RATE\",\"ok\":false}");
        }
    } else if (cmd == "SPK_SWAP_CLK") {
        int tmp = gSpkLrclkPin; gSpkLrclkPin = gSpkBclkPin; gSpkBclkPin = tmp;
        if (hasSpkI2s) { deinitSpkI2s(); ensureSpkI2s(); }
        txPrintf("ACK:{\"cmd\":\"SPK_SWAP_CLK\",\"lrclk\":%d,\"bclk\":%d}\n", gSpkLrclkPin, gSpkBclkPin);
    } else if (cmd.startsWith("SPK_TONE:")) {
        if (gSpkSdMode == SPK_SD_LOW) {
            txPrintln("ACK:{\"cmd\":\"SPK_TONE\",\"ok\":false,\"err\":\"SPK_SD_LOW\"}");
        } else if (ensureSpkI2s()) {
            int p1 = cmd.indexOf(':', 9);
            int p2 = (p1 > 0) ? cmd.indexOf(':', p1 + 1) : -1;
            float f = (p1 > 0) ? cmd.substring(9, p1).toFloat() : cmd.substring(9).toFloat();
            uint32_t dur = (p1 > 0) ? (uint32_t)((p2 > 0) ? cmd.substring(p1 + 1, p2).toInt() : cmd.substring(p1 + 1).toInt()) : 200UL;
            uint8_t vol = (p2 > 0) ? (uint8_t)constrain(cmd.substring(p2 + 1).toInt(), 0, 100) : gSpkVol;
            gSpkToneFreq   = constrain(f, 50.0f, 8000.0f);
            gSpkToneVol    = vol;
            gSpkTonePhase  = 0.0f;
            gSpkToneEndMs  = millis() + constrain(dur, 20UL, 10000UL);
            gSpkToneActive = true;
            txPrintf("ACK:{\"cmd\":\"SPK_TONE\",\"ok\":true,\"freq\":%.0f,\"ms\":%lu}\n", gSpkToneFreq, (unsigned long)dur);
        }
    } else if (cmd == "SPK_STOP") {
        gSpkToneActive = false;
        spkRingClear();
        if (gSpkMutex && xSemaphoreTake(gSpkMutex, pdMS_TO_TICKS(20)) == pdTRUE) {
            if (hasSpkI2s) i2s_zero_dma_buffer(I2S_NUM_1);
            xSemaphoreGive(gSpkMutex);
        }
        txPrintln("ACK:{\"cmd\":\"SPK_STOP\",\"ok\":true}");
    } else {
        txPrintf("ACK:{\"cmd\":\"UNKNOWN\",\"ok\":false,\"raw\":\"%s\"}\n", jsonEscape(cmd).c_str());
    }
}

static void pollSerial() {
    while (Serial.available()) {
        char c = (char)Serial.read();
        if (c == '\r') continue;
        if (c == '\n') {
            gSerialRxBuf[gSerialRxLen] = '\0';
            if (gSerialRxLen > 0) handleCommand(gSerialRxBuf, gSerialRxLen);
            gSerialRxLen = 0;
        } else if (gSerialRxLen < RX_BUF_SIZE - 1) {
            gSerialRxBuf[gSerialRxLen++] = c;
        } else {
            gSerialRxLen = 0; // Overflow guard
        }
    }
}

// ============================================================================
// SETUP & MAIN LOOP
// ============================================================================
void setup() {
    // Immediate safe outputs on boot
    pinMode(PUMP_RELAY_PIN, OUTPUT);
    digitalWrite(PUMP_RELAY_PIN, LOW);
    applySpkSdMode(SPK_SD_LOW); // Mute MAX98357A safely on boot
    pinMode(STATUS_LED_PIN, OUTPUT);
    digitalWrite(STATUS_LED_PIN, LOW);
    pinMode(WATER_LEVEL_PIN, INPUT);
    pinMode(MPU_INT_PIN, INPUT);
    analogReadResolution(12);
    analogSetPinAttenuation(SOIL_ADC_PIN, ADC_11db);

    Serial.setRxBufferSize(8192);
    Serial.begin(115200);

    // Load NVS calibration & settings
    gPrefs.begin("aplant", false);
    soilDryAdc   = constrain(gPrefs.getInt("dry", SOIL_DEFAULT_DRY_ADC), 0, 4095);
    soilWetAdc   = constrain(gPrefs.getInt("wet", SOIL_DEFAULT_WET_ADC), 0, 4095);
    if (soilDryAdc - soilWetAdc < SOIL_MIN_SPAN_ADC) {
        soilDryAdc = SOIL_DEFAULT_DRY_ADC;
        soilWetAdc = SOIL_DEFAULT_WET_ADC;
    }
    soilDryMv      = gPrefs.getInt("dryMv", soilAdcToEstMv(soilDryAdc));
    soilWetMv      = gPrefs.getInt("wetMv", soilAdcToEstMv(soilWetAdc));
    thresholdPct   = constrain(gPrefs.getInt("thr", 35), 10, 80);
    pumpPulseDurMs = constrain((uint32_t)gPrefs.getUInt("pulseMs", 3000), 500UL, 15000UL);
    pumpSoakDurMs  = constrain((uint32_t)gPrefs.getUInt("soakMs", 2000), 500UL, 10000UL);
    pumpMaxCycles  = (uint8_t)constrain((int)gPrefs.getUChar("maxCyc", 5), 1, 10);
    rollOffset     = gPrefs.getFloat("rOff", 0.0f);
    pitchOffset    = gPrefs.getFloat("pOff", 0.0f);
    gxBias         = gPrefs.getFloat("gxB", 0.0f);
    gyBias         = gPrefs.getFloat("gyB", 0.0f);
    gzBias         = gPrefs.getFloat("gzB", 0.0f);
    gAutoDarkSleep = gPrefs.getBool("darkSlp", true);
    gDarkLuxThr    = gPrefs.getFloat("darkLux", 10.0f);
    gWakeSens      = (uint8_t)constrain((int)gPrefs.getUChar("wakeSens", 60), 10, 100);
    gOledFlip1     = gPrefs.getBool("flip1", false);
    gOledFlip2     = gPrefs.getBool("flip2", false);
    gWifiEnabled   = gPrefs.getBool("wEn", true);
    gWifiSsid      = gPrefs.getString("ssid", DEFAULT_WIFI_SSID);
    gWifiPass      = gPrefs.getString("pass", DEFAULT_WIFI_PASS);
    gTcpHost       = gPrefs.getString("tcpHost", DEFAULT_TCP_HOST);
    gTcpPort       = gPrefs.getUShort("tcpPort", DEFAULT_TCP_PORT);
    sampleSoilSensor();

    // Init 2 independent I2C buses
    Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN, 400000);
    Wire.setTimeOut(50);
    Wire1.begin(OLED2_SDA_PIN, OLED2_SCL_PIN, 400000);
    Wire1.setTimeOut(50);

    // Probe dual OLEDs (0x3C or 0x3D)
    if (i2cProbe(Wire, 0x3C))      { oled1Addr = 0x3C; hasOled1 = true; }
    else if (i2cProbe(Wire, 0x3D)) { oled1Addr = 0x3D; hasOled1 = true; }
    if (hasOled1) { oledInit(Wire, oled1Addr); oledApplyFlip(Wire, oled1Addr, gOledFlip1); }
    else gErrCodes |= ERR_OLED1_FAULT;

    if (i2cProbe(Wire1, 0x3C))      { oled2Addr = 0x3C; hasOled2 = true; }
    else if (i2cProbe(Wire1, 0x3D)) { oled2Addr = 0x3D; hasOled2 = true; }
    if (hasOled2) { oledInit(Wire1, oled2Addr); oledApplyFlip(Wire1, oled2Addr, gOledFlip2); }
    else gErrCodes |= ERR_OLED2_FAULT;

    // Auto-probe I2C sensors across Wire (Bus 0) & Wire1 (Bus 1) + init Mic & Wi-Fi
    initMpu6050();
    initAht20();
    initBmp280();
    initBh1750();
    initMic();
    initSpeakerSystem();
    initWifi();

    // Initial XKC state
    xkcStable = xkcCandidate = digitalRead(WATER_LEVEL_PIN);
    gTankOk = xkcActiveLow ? (xkcStable == LOW) : (xkcStable == HIGH);
    if (!gTankOk) gErrCodes |= ERR_TANK_EMPTY;

    emitEvent("BOOT", FW_VERSION);
    emitSystemInfo();
}

void loop() {
    static uint32_t lastEnvMs  = 0;
    static uint32_t lastOledMs = 0;
    static uint32_t lastTelMs  = 0;
    static uint32_t lastWaveMs = 0;

    pollSerial();
    pollWifiAndTcp();
    pollMic();
    pollSpeaker();
    updateMpu6050();

    uint32_t now = millis();

    // Soil, XKC, Pump timers (10Hz)
    static uint32_t lastFastCtrlMs = 0;
    if (now - lastFastCtrlMs >= 100) {
        lastFastCtrlMs = now;
        updateSoilAndWater();
    }

    // I2C Environment sensors (1Hz)
    if (now - lastEnvMs >= 1000) {
        lastEnvMs = now;
        readAht20();
        readBmp280();
        readBh1750();
        if (gLedMode == 2) digitalWrite(STATUS_LED_PIN, !digitalRead(STATUS_LED_PIN));

        // Auto sleep after sustained darkness (15s hysteresis)
        if (gAutoDarkSleep && hasBh1750 && gLux < gDarkLuxThr && pumpPhase == PUMP_IDLE && !gTiltCritical) {
            if (gDarkSinceMs == 0) gDarkSinceMs = now;
            if (!gSleeping && (now - gDarkSinceMs >= 15000UL)) {
                enterSleepState("Troi toi (< nguong Lux), tu dong ngu");
            }
        } else {
            gDarkSinceMs = 0;
        }
    }

    if (now - lastLipMs > 300) {
        gLipLevel = 0;
    }

    // Natural blinking every ~4.2s
    if (!isBlinking && (now - lastBlinkMs > 4200)) {
        isBlinking = true;
        blinkStartMs = now;
        lastBlinkMs = now;
    } else if (isBlinking && (now - blinkStartMs > 140)) {
        isBlinking = false;
    }

    // Emotion priority
    if (gSleeping) gEmotion = "SLEEP";
    else if (now < gWakeAnimUntilMs) gEmotion = "WAKING";
    else if (gEmoOverride.length() > 0) gEmotion = gEmoOverride;
    else if (gDynG > 1.0f || gTilt >= 135.0f) gEmotion = "DIZZY";
    else if (gTilt > 45.0f) gEmotion = "SAD";
    else if (pumpPhase == PUMP_RUNNING_3S || pumpPhase == PUMP_SOAKING_2S) gEmotion = "LOVE";
    else if (!gTankOk || gSoilPct < (float)thresholdPct) gEmotion = "THIRSTY";
    else if (hasBh1750 && gLux < gDarkLuxThr) gEmotion = "SLEEPY";
    else gEmotion = "HAPPY";

    // Auto OLED eye rendering (skipped when in STREAM mode so external app owns pixels)
    if (!gOledStreamMode && (now - lastOledMs >= 50)) {
        lastOledMs = now;
        float rAdj = wrapDeg180(gRoll - rollOffset);
        float pAdj = wrapDeg180(gPitch - pitchOffset);
        if (hasOled1) {
            renderEyeToBuffer(oledBuf1, true, gEmotion, gLipLevel, rAdj, pAdj, isBlinking, now);
            oledFlush(Wire, oled1Addr, oledBuf1);
        }
        if (hasOled2) {
            renderEyeToBuffer(oledBuf2, false, gEmotion, gLipLevel, rAdj, pAdj, isBlinking, now);
            oledFlush(Wire1, oled2Addr, oledBuf2);
        }
    }

    if (gMicWaveStream && (now - lastWaveMs >= 50)) {
        lastWaveMs = now;
        emitMicWave();
    }

    if (now - lastTelMs >= gTelIntervalMs) {
        lastTelMs = now;
        emitTelemetry();
    }
}
