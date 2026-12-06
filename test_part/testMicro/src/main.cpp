/**
 * ============================================================================
 * FIRMWARE TEST CHUYEN SAU MICRO SO I2S INMP441 & SPEECH-TO-TEXT (ESP32-S3)
 * ============================================================================
 * Thiet ke chuyen dung de:
 *   1. Ve bieu do song am thoi gian thuc (64 diem Waveform + RMS + Peak + dBFS + dB SPL)
 *      voi toc do 25 Hz khong bi nghen boi bat ky cam bien I2C hay OLED nao.
 *   2. Thu am Lossless 100% khong rot mau (16000 Hz, 16-bit Mono) vao bo dem
 *      PSRAM / RAM tren ESP32-S3 (co Pre-roll 300ms), sau do truyen nguyen ven
 *      goi am thanh ve Python qua Base64 theo tung dong (PCM_B64:<seq>:<data>)
 *      -> Chay muot 100% ngay ca o baudrate 115200 ma KHONG BAO GIO bi meo tieng!
 *   3. Ho tro 2 che do thu am chuyen thanh chu (STT):
 *      - Thu co dinh theo lenh: REC:<1..6> (thu ngay N giay va gui ve PC)
 *      - Tu dong bat giong noi (AUTO_VAD:ON): Khi ban bat dau noi (RMS > nguong),
 *        ESP32 tu ghép 300ms pre-roll + thu den khi ban ngung noi 0.8s roi gui
 *        doan cau noi sach 100% ve Python de chuyen thanh van ban!
 * ============================================================================
 */

#include <Arduino.h>
#include <driver/i2s.h>
#include <esp_heap_caps.h>
#include <math.h>
#include <stdint.h>
#include <string.h>

#ifndef MIC_WS_PIN
#define MIC_WS_PIN 4
#endif
#ifndef MIC_SCK_PIN
#define MIC_SCK_PIN 5
#endif
#ifndef MIC_SD_PIN
#define MIC_SD_PIN 6
#endif
#ifndef SPK_SD_PIN
#define SPK_SD_PIN 18
#endif
#ifndef PUMP_RELAY_PIN
#define PUMP_RELAY_PIN 14
#endif

static constexpr uint32_t SAMPLE_RATE = 16000;
static constexpr size_t   DMA_FRAMES  = 256; // 16ms per block @ 16kHz
static constexpr size_t   MAX_REC_SEC = 6;
static constexpr size_t   MAX_SAMPLES = SAMPLE_RATE * MAX_REC_SEC; // 96000 samples (192 KB)
static constexpr size_t   PREROLL_SAMPLES = SAMPLE_RATE * 3 / 10;  // 4800 samples (300ms)

static bool     g_micOk         = false;
static float    g_dcOffset      = 0.0f;
static float    g_gain          = 1.5f;
static float    g_vadThreshPct  = 7.0f;
static bool     g_autoVad       = false;
static uint8_t  g_chanMode      = 0; // 0=AUTO, 1=LEFT, 2=RIGHT

// Real-time metrics
static float    g_rmsPct        = 0.0f;
static float    g_peakPct       = 0.0f;
static float    g_dbfs          = -90.0f;
static float    g_dbSpl         = 30.0f;
static bool     g_vadActive     = false;
static char     g_activeChan    = 'L';
static int8_t   g_wave64[64];
static uint32_t g_totalFrames   = 0;
static uint32_t g_fpsMeasured   = 16000;
static uint32_t g_fpsCounter    = 0;
static uint32_t g_lastFpsMs     = 0;
static uint32_t g_lastTelemetryMs = 0;

// Audio buffers (allocated in PSRAM if available, fallback to internal SRAM)
static int16_t* g_recBuf        = nullptr;
static size_t   g_recCapacity   = 0;
static int16_t  g_prerollBuf[PREROLL_SAMPLES];
static size_t   g_prerollWrite  = 0;
static bool     g_prerollFull   = false;

// Recording state machine
enum class RecState : uint8_t {
    IDLE = 0,
    FIXED_REC = 1,
    VAD_REC = 2,
};
static RecState g_recState      = RecState::IDLE;
static size_t   g_recLen        = 0;
static size_t   g_recTarget     = 0;
static uint32_t g_silenceFrames = 0;
static String   g_rxLine;

static const char B64_TBL[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

static bool initMicI2S() {
    if (g_micOk) {
        i2s_driver_uninstall(I2S_NUM_0);
        g_micOk = false;
    }

    i2s_config_t cfg = {};
    cfg.mode = static_cast<i2s_mode_t>(I2S_MODE_MASTER | I2S_MODE_RX);
    cfg.sample_rate = SAMPLE_RATE;
    cfg.bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT;
    cfg.channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT;
    cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
    cfg.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
    cfg.dma_buf_count = 8;
    cfg.dma_buf_len = DMA_FRAMES;
    cfg.use_apll = false;

    i2s_pin_config_t pins = {};
    pins.mck_io_num = I2S_PIN_NO_CHANGE;
    pins.bck_io_num = MIC_SCK_PIN;
    pins.ws_io_num = MIC_WS_PIN;
    pins.data_out_num = I2S_PIN_NO_CHANGE;
    pins.data_in_num = MIC_SD_PIN;

    if (i2s_driver_install(I2S_NUM_0, &cfg, 0, nullptr) != ESP_OK) return false;
    if (i2s_set_pin(I2S_NUM_0, &pins) != ESP_OK) {
        i2s_driver_uninstall(I2S_NUM_0);
        return false;
    }
    i2s_zero_dma_buffer(I2S_NUM_0);
    g_micOk = true;
    return true;
}

static void allocateRecBuffer() {
    g_recBuf = static_cast<int16_t*>(heap_caps_malloc(MAX_SAMPLES * sizeof(int16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (g_recBuf) {
        g_recCapacity = MAX_SAMPLES;
        return;
    }
    // Fallback to internal RAM (4 seconds = 64000 samples = 128 KB)
    size_t fallbackSamples = SAMPLE_RATE * 4;
    g_recBuf = static_cast<int16_t*>(malloc(fallbackSamples * sizeof(int16_t)));
    g_recCapacity = g_recBuf ? fallbackSamples : 0;
}

static void sendRecordedBufferToPC(const char* triggerReason) {
    if (!g_recBuf || g_recLen < 1600) { // ignore < 0.1s
        g_recLen = 0;
        g_recState = RecState::IDLE;
        return;
    }

    Serial.printf("PCM_START:{\"sr\":%u,\"samples\":%u,\"reason\":\"%s\",\"gain\":%.2f}\n",
                  (unsigned)SAMPLE_RATE, (unsigned)g_recLen, triggerReason, g_gain);

    // Send in 512-sample chunks (1024 bytes -> 1368 base64 chars per line)
    const size_t chunkSamples = 512;
    uint32_t seq = 0;
    String line;
    line.reserve(1420);

    for (size_t offset = 0; offset < g_recLen; offset += chunkSamples) {
        size_t n = min(chunkSamples, g_recLen - offset);
        const uint8_t* raw = reinterpret_cast<const uint8_t*>(&g_recBuf[offset]);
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
        Serial.println(line);
        if ((seq & 7) == 0) {
            Serial.flush();
        }
    }

    Serial.printf("PCM_END:{\"chunks\":%u,\"samples\":%u}\n", (unsigned)seq, (unsigned)g_recLen);
    Serial.flush();

    // Clear DMA backlog accumulated during serial transfer
    i2s_zero_dma_buffer(I2S_NUM_0);
    g_recLen = 0;
    g_prerollWrite = 0;
    g_prerollFull = false;
    g_recState = RecState::IDLE;
}

static void copyPrerollToRecBuf() {
    if (!g_recBuf) return;
    g_recLen = 0;
    if (!g_prerollFull) {
        memcpy(g_recBuf, g_prerollBuf, g_prerollWrite * sizeof(int16_t));
        g_recLen = g_prerollWrite;
    } else {
        size_t tail = PREROLL_SAMPLES - g_prerollWrite;
        memcpy(g_recBuf, &g_prerollBuf[g_prerollWrite], tail * sizeof(int16_t));
        memcpy(&g_recBuf[tail], g_prerollBuf, g_prerollWrite * sizeof(int16_t));
        g_recLen = PREROLL_SAMPLES;
    }
}

static void processMicBlock() {
    if (!g_micOk) return;

    static int32_t rawStereo[DMA_FRAMES * 2];
    static int16_t cleanPcm[DMA_FRAMES];
    size_t bytesRead = 0;
    esp_err_t err = i2s_read(I2S_NUM_0, rawStereo, sizeof(rawStereo), &bytesRead, pdMS_TO_TICKS(20));
    if (err != ESP_OK || bytesRead < sizeof(int32_t) * 16) return;

    size_t frames = bytesRead / (sizeof(int32_t) * 2);
    g_totalFrames += frames;
    g_fpsCounter += frames;

    uint32_t now = millis();
    if (now - g_lastFpsMs >= 1000) {
        g_fpsMeasured = (g_fpsCounter * 1000UL) / max(1UL, (unsigned long)(now - g_lastFpsMs));
        g_fpsCounter = 0;
        g_lastFpsMs = now;
    }

    double sumSq = 0.0;
    float maxAbs = 0.0f;
    uint32_t leftEnergy = 0, rightEnergy = 0;

    size_t step64 = max((size_t)1, frames / 64);

    for (size_t i = 0; i < frames; i++) {
        int32_t left24  = rawStereo[i * 2] >> 8;
        int32_t right24 = rawStereo[i * 2 + 1] >> 8;
        leftEnergy  += (uint32_t)(abs(left24) >> 8);
        rightEnergy += (uint32_t)(abs(right24) >> 8);

        int32_t s24 = 0;
        if (g_chanMode == 1) s24 = left24;
        else if (g_chanMode == 2) s24 = right24;
        else s24 = (abs(left24) >= abs(right24)) ? left24 : right24;

        float norm = static_cast<float>(s24) / 8388608.0f;
        g_dcOffset = 0.995f * g_dcOffset + 0.005f * norm;
        float ac = (norm - g_dcOffset) * g_gain * 6.0f;
        if (ac > 1.0f) ac = 1.0f;
        if (ac < -1.0f) ac = -1.0f;

        cleanPcm[i] = static_cast<int16_t>(ac * 32767.0f);

        float a = fabsf(ac);
        sumSq += static_cast<double>(ac * ac);
        if (a > maxAbs) maxAbs = a;

        size_t wIdx = i / step64;
        if (wIdx < 64) {
            int val = static_cast<int>(ac * 100.0f);
            g_wave64[wIdx] = static_cast<int8_t>(constrain(val, -100, 100));
        }
    }

    g_activeChan = (leftEnergy >= rightEnergy) ? 'L' : 'R';
    float instRms = sqrtf(static_cast<float>(sumSq / frames)) * 100.0f;
    float instPeak = maxAbs * 100.0f;
    g_rmsPct = 0.65f * g_rmsPct + 0.35f * constrain(instRms, 0.0f, 100.0f);
    g_peakPct = 0.55f * g_peakPct + 0.45f * constrain(instPeak, 0.0f, 100.0f);

    float rmsNorm = g_rmsPct / 100.0f;
    g_dbfs = (rmsNorm > 0.00003f) ? (20.0f * log10f(rmsNorm)) : -90.0f;
    g_dbSpl = constrain(94.0f + g_dbfs + 12.0f, 28.0f, 115.0f);
    g_vadActive = (instRms >= g_vadThreshPct);

    // State machine for recording
    if (g_recState == RecState::FIXED_REC && g_recBuf) {
        size_t space = (g_recTarget > g_recLen) ? (g_recTarget - g_recLen) : 0;
        size_t toCopy = min(frames, space);
        if (toCopy > 0) {
            memcpy(&g_recBuf[g_recLen], cleanPcm, toCopy * sizeof(int16_t));
            g_recLen += toCopy;
        }
        if (g_recLen >= g_recTarget) {
            sendRecordedBufferToPC("MANUAL_REC");
        }
    } else if (g_recState == RecState::VAD_REC && g_recBuf) {
        size_t space = (g_recCapacity > g_recLen) ? (g_recCapacity - g_recLen) : 0;
        size_t toCopy = min(frames, space);
        if (toCopy > 0) {
            memcpy(&g_recBuf[g_recLen], cleanPcm, toCopy * sizeof(int16_t));
            g_recLen += toCopy;
        }
        if (g_vadActive) {
            g_silenceFrames = 0;
        } else {
            g_silenceFrames += frames;
        }
        // Cut sentence after 0.85s of silence or buffer full
        if (g_silenceFrames >= (SAMPLE_RATE * 85 / 100) || g_recLen >= g_recCapacity) {
            sendRecordedBufferToPC("AUTO_VAD");
        }
    } else {
        // IDLE: maintain 300ms pre-roll ring buffer
        for (size_t i = 0; i < frames; i++) {
            g_prerollBuf[g_prerollWrite] = cleanPcm[i];
            g_prerollWrite++;
            if (g_prerollWrite >= PREROLL_SAMPLES) {
                g_prerollWrite = 0;
                g_prerollFull = true;
            }
        }
        if (g_autoVad && g_vadActive && g_recBuf) {
            copyPrerollToRecBuf();
            g_silenceFrames = 0;
            g_recState = RecState::VAD_REC;
            Serial.println("EVT:{\"event\":\"VAD_START\",\"detail\":\"Phat hien giong noi, dang thu...\"}");
        }
    }
}

static void emitTelemetry() {
    String out;
    out.reserve(380);
    out += "MIC:{\"ok\":";
    out += g_micOk ? "true" : "false";
    out += ",\"rms\":";
    out += String(g_rmsPct, 1);
    out += ",\"peak\":";
    out += String(g_peakPct, 1);
    out += ",\"dbfs\":";
    out += String(g_dbfs, 1);
    out += ",\"db\":";
    out += String(g_dbSpl, 1);
    out += ",\"vad\":";
    out += g_vadActive ? "true" : "false";
    out += ",\"auto_vad\":";
    out += g_autoVad ? "true" : "false";
    out += ",\"rec_state\":";
    out += String((int)g_recState);
    out += ",\"gain\":";
    out += String(g_gain, 2);
    out += ",\"thr\":";
    out += String(g_vadThreshPct, 1);
    out += ",\"fps\":";
    out += String(g_fpsMeasured);
    out += ",\"ch\":\"";
    out += g_activeChan;
    out += "\",\"wave\":[";
    for (int i = 0; i < 64; i++) {
        if (i > 0) out += ',';
        out += String((int)g_wave64[i]);
    }
    out += "]}";
    Serial.println(out);
}

static void handleCommand(const String& cmd) {
    if (cmd == "PING") {
        Serial.printf("ACK:{\"cmd\":\"PING\",\"ok\":true,\"buf_samples\":%u}\n", (unsigned)g_recCapacity);
    } else if (cmd.startsWith("REC:")) {
        float sec = constrain(cmd.substring(4).toFloat(), 0.5f, (float)MAX_REC_SEC);
        if (g_recBuf && g_recCapacity > 0) {
            g_recTarget = min(g_recCapacity, (size_t)(sec * SAMPLE_RATE));
            g_recLen = 0;
            g_recState = RecState::FIXED_REC;
            Serial.printf("EVT:{\"event\":\"REC_START\",\"sec\":%.1f}\n", sec);
        }
    } else if (cmd == "STOP") {
        g_recState = RecState::IDLE;
        g_recLen = 0;
        g_autoVad = false;
        Serial.println("ACK:{\"cmd\":\"STOP\",\"ok\":true}");
    } else if (cmd.startsWith("AUTO_VAD:")) {
        g_autoVad = (cmd.substring(9).toInt() != 0 || cmd.endsWith("ON"));
        if (!g_autoVad && g_recState == RecState::VAD_REC) {
            g_recState = RecState::IDLE;
            g_recLen = 0;
        }
        Serial.printf("ACK:{\"cmd\":\"AUTO_VAD\",\"on\":%s}\n", g_autoVad ? "true" : "false");
    } else if (cmd.startsWith("GAIN:")) {
        g_gain = constrain(cmd.substring(5).toFloat(), 0.2f, 12.0f);
        Serial.printf("ACK:{\"cmd\":\"GAIN\",\"val\":%.2f}\n", g_gain);
    } else if (cmd.startsWith("THR:")) {
        g_vadThreshPct = constrain(cmd.substring(4).toFloat(), 1.0f, 60.0f);
        Serial.printf("ACK:{\"cmd\":\"THR\",\"val\":%.1f}\n", g_vadThreshPct);
    } else if (cmd.startsWith("CHAN:")) {
        String c = cmd.substring(5);
        if (c == "LEFT") g_chanMode = 1;
        else if (c == "RIGHT") g_chanMode = 2;
        else g_chanMode = 0;
        Serial.printf("ACK:{\"cmd\":\"CHAN\",\"mode\":%u}\n", g_chanMode);
    }
}

static void pollSerial() {
    while (Serial.available()) {
        char c = (char)Serial.read();
        if (c == '\r') continue;
        if (c == '\n') {
            g_rxLine.trim();
            if (g_rxLine.length() > 0) handleCommand(g_rxLine);
            g_rxLine = "";
        } else if (g_rxLine.length() < 120) {
            g_rxLine += c;
        }
    }
}

void setup() {
    pinMode(PUMP_RELAY_PIN, OUTPUT);
    digitalWrite(PUMP_RELAY_PIN, LOW);
    pinMode(SPK_SD_PIN, OUTPUT);
    digitalWrite(SPK_SD_PIN, LOW);

    Serial.begin(115200);
    allocateRecBuffer();
    initMicI2S();
    g_lastFpsMs = millis();
}

void loop() {
    pollSerial();
    processMicBlock();

    uint32_t now = millis();
    if (now - g_lastTelemetryMs >= 40) { // 25 Hz smooth oscilloscope update
        g_lastTelemetryMs = now;
        emitTelemetry();
    }
}
