#include <Arduino.h>
#include <driver/i2s.h>
#include <esp_heap_caps.h>
#include <math.h>
#include <string.h>

// ============================================================================
// ESP32 THUONG 30 CHAN (DevKit V1 / WROOM-32) - SPEAKER TESTER (MAX98357A)
// ============================================================================
// So do chan mac dinh:
//   - BCLK -> GPIO 26 (D26)
//   - LRC  -> GPIO 25 (D25)
//   - DIN  -> GPIO 22 (D22)
//   - SD   -> GPIO 27 (D27)  [Tuy chon; mac dinh FLOAT = bat san]
//   - LED  -> GPIO 2  (LED xanh tren board)
// ============================================================================

#ifndef SPK_BCLK_PIN
#define SPK_BCLK_PIN 26
#endif

#ifndef SPK_LRC_PIN
#define SPK_LRC_PIN 25
#endif

#ifndef SPK_DIN_PIN
#define SPK_DIN_PIN 22
#endif

#ifndef SPK_SD_PIN
#define SPK_SD_PIN 27
#endif

#ifndef STATUS_LED_PIN
#define STATUS_LED_PIN 2
#endif

static const char *FW_VERSION = "SPK_TEST_ESP32_30PIN_v1.0";
static const i2s_port_t SPK_I2S_PORT = I2S_NUM_0;
static const float TWO_PI_F = 6.28318530718f;

enum SdMode : uint8_t { SD_LOW = 0, SD_HIGH = 1, SD_FLOAT = 2 };
enum OutChannel : uint8_t { CH_BOTH = 0, CH_LEFT = 1, CH_RIGHT = 2 };
enum WaveType : uint8_t { WAVE_SINE = 0, WAVE_SQUARE = 1, WAVE_TRIANGLE = 2, WAVE_NOISE = 3 };
enum PlayMode : uint8_t { PLAY_IDLE = 0, PLAY_TONE = 1, PLAY_SWEEP = 2, PLAY_MELODY = 3, PLAY_WAV = 4 };

struct NoteStep {
    uint16_t freqHz;   // 0 = nghi (silence)
    uint16_t durMs;
};

// --- Cau hinh phan cung & am thanh ---
static int        gBclkPin      = SPK_BCLK_PIN;
static int        gLrcPin       = SPK_LRC_PIN;
static int        gDinPin       = SPK_DIN_PIN;
static int        gSdPin        = SPK_SD_PIN;
static bool       gClkSwapped   = false;
static bool       gI2sReady     = false;

static SdMode     gSdMode       = SD_FLOAT; // Mac dinh FLOAT de loa san sang ngay
static OutChannel gOutChan      = CH_BOTH;
static uint32_t   gSampleRate   = 16000;
static uint8_t    gMasterVol    = 55;       // 0..100%

// --- Trang thai phat hien tai ---
static PlayMode   gPlayMode     = PLAY_IDLE;
static WaveType   gWaveType     = WAVE_SINE;
static float      gCurFreq      = 440.0f;
static float      gSweepStart   = 100.0f;
static float      gSweepEnd     = 4000.0f;
static float      gPhase        = 0.0f;
static uint32_t   gPlayStartMs  = 0;
static uint32_t   gPlayDurMs    = 0;
static uint8_t    gPlayVol      = 55;
static uint32_t   gNoiseSeed    = 0x12345678UL;

// --- Giai dieu mau ---
static const NoteStep *gMelodyNotes = nullptr;
static size_t          gMelodyLen   = 0;
static size_t          gMelodyIdx   = 0;
static uint32_t        gNoteEndMs   = 0;
static char            gMelodyName[16] = "NONE";

static const NoteStep MELODY_BOOT[] = {
    {523, 110}, {659, 110}, {784, 110}, {1047, 240}
};
static const NoteStep MELODY_SCALE[] = {
    {262, 220}, {294, 220}, {330, 220}, {349, 220},
    {392, 220}, {440, 220}, {494, 220}, {523, 380}
};
static const NoteStep MELODY_CHIME[] = {
    {880, 220}, {0, 50}, {659, 380}
};
static const NoteStep MELODY_HAPPY[] = {
    {587, 100}, {784, 100}, {988, 120}, {0, 40},
    {880, 100}, {1175, 220}, {0, 40}, {988, 120}, {1319, 280}
};
static const NoteStep MELODY_ALERT[] = {
    {1200, 140}, {0, 90}, {1200, 140}, {0, 90}, {1600, 260}
};

// --- Bo dem RAM phat WAV/PCM tu PC ---
static int16_t   *gWavBuf        = nullptr;
static size_t     gWavCapSamples = 0;
static size_t     gWavLenSamples = 0;
static size_t     gWavPlayPos    = 0;
static uint32_t   gWavRate       = 16000;

// --- Serial RX buffer ---
static char       gRxLine[2048];
static size_t     gRxLen         = 0;
static uint32_t   gLastTelMs     = 0;

// ============================================================================
// TIEN ICH CHUOI & BASE64
// ============================================================================
static const char *sdModeStr(SdMode m) {
    switch (m) {
        case SD_HIGH:  return "HIGH";
        case SD_FLOAT: return "FLOAT";
        default:       return "LOW";
    }
}

static const char *chanStr(OutChannel c) {
    switch (c) {
        case CH_LEFT:  return "LEFT";
        case CH_RIGHT: return "RIGHT";
        default:       return "BOTH";
    }
}

static const char *waveStr(WaveType w) {
    switch (w) {
        case WAVE_SQUARE:   return "SQUARE";
        case WAVE_TRIANGLE: return "TRIANGLE";
        case WAVE_NOISE:    return "NOISE";
        default:            return "SINE";
    }
}

static const char *playModeStr(PlayMode m) {
    switch (m) {
        case PLAY_TONE:   return "TONE";
        case PLAY_SWEEP:  return "SWEEP";
        case PLAY_MELODY: return "MELODY";
        case PLAY_WAV:    return "WAV";
        default:          return "IDLE";
    }
}

static int b64Val(char c) {
    if (c >= 'A' && c <= 'Z') return c - 'A';
    if (c >= 'a' && c <= 'z') return c - 'a' + 26;
    if (c >= '0' && c <= '9') return c - '0' + 52;
    if (c == '+') return 62;
    if (c == '/') return 63;
    return -1;
}

static size_t base64Decode(const char *src, uint8_t *dst, size_t maxOut) {
    size_t outLen = 0;
    int val = 0;
    int valb = -8;
    for (const char *p = src; *p; ++p) {
        if (*p == '=') break;
        int d = b64Val(*p);
        if (d < 0) continue;
        val = (val << 6) + d;
        valb += 6;
        if (valb >= 0) {
            if (outLen < maxOut) {
                dst[outLen++] = (uint8_t)((val >> valb) & 0xFF);
            }
            valb -= 8;
        }
    }
    return outLen;
}

// ============================================================================
// DIEU KHIEN PHAN CUNG MAX98357A & I2S
// ============================================================================
static void applySdMode(SdMode m) {
    gSdMode = m;
    if (m == SD_FLOAT) {
        pinMode(gSdPin, INPUT);
    } else if (m == SD_HIGH) {
        pinMode(gSdPin, OUTPUT);
        digitalWrite(gSdPin, HIGH);
    } else {
        pinMode(gSdPin, OUTPUT);
        digitalWrite(gSdPin, LOW);
    }
}

static void deinitI2s() {
    if (gI2sReady) {
        i2s_zero_dma_buffer(SPK_I2S_PORT);
        i2s_driver_uninstall(SPK_I2S_PORT);
        gI2sReady = false;
    }
}

static bool initI2s(uint32_t sampleRate) {
    deinitI2s();
    gSampleRate = sampleRate;

    i2s_config_t cfg = {};
    cfg.mode                 = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_TX);
    cfg.sample_rate          = gSampleRate;
    cfg.bits_per_sample      = I2S_BITS_PER_SAMPLE_16BIT;
    cfg.channel_format       = I2S_CHANNEL_FMT_RIGHT_LEFT;
    cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
    cfg.intr_alloc_flags     = ESP_INTR_FLAG_LEVEL1;
    cfg.dma_buf_count        = 8;
    cfg.dma_buf_len          = 128;
    cfg.use_apll             = false;
    cfg.tx_desc_auto_clear   = true;

    i2s_pin_config_t pins = {};
    pins.bck_io_num   = gBclkPin;
    pins.ws_io_num    = gLrcPin;
    pins.data_out_num = gDinPin;
    pins.data_in_num  = I2S_PIN_NO_CHANGE;

    if (i2s_driver_install(SPK_I2S_PORT, &cfg, 0, nullptr) != ESP_OK) {
        return false;
    }
    if (i2s_set_pin(SPK_I2S_PORT, &pins) != ESP_OK) {
        i2s_driver_uninstall(SPK_I2S_PORT);
        return false;
    }
    i2s_zero_dma_buffer(SPK_I2S_PORT);
    gI2sReady = true;
    return true;
}

static void stopPlayback() {
    gPlayMode = PLAY_IDLE;
    gMelodyNotes = nullptr;
    gMelodyLen = 0;
    gMelodyIdx = 0;
    if (gI2sReady) {
        i2s_zero_dma_buffer(SPK_I2S_PORT);
    }
    digitalWrite(STATUS_LED_PIN, LOW);
}

static void freeWavBuffer() {
    if (gWavBuf) {
        free(gWavBuf);
        gWavBuf = nullptr;
    }
    gWavCapSamples = 0;
    gWavLenSamples = 0;
    gWavPlayPos = 0;
}

// ============================================================================
// TONG HOP AM THANH & PHAT KHONG CHAN (NON-BLOCKING)
// ============================================================================
static inline float nextWaveSample(WaveType w, float phase) {
    switch (w) {
        case WAVE_SQUARE:
            return (phase < 3.14159265f) ? 0.8f : -0.8f;
        case WAVE_TRIANGLE: {
            float t = phase / TWO_PI_F; // 0..1
            return (t < 0.5f) ? (4.0f * t - 1.0f) : (3.0f - 4.0f * t);
        }
        case WAVE_NOISE: {
            gNoiseSeed ^= gNoiseSeed << 13;
            gNoiseSeed ^= gNoiseSeed >> 17;
            gNoiseSeed ^= gNoiseSeed << 5;
            return ((float)((int32_t)gNoiseSeed) / 2147483648.0f) * 0.7f;
        }
        default:
            return sinf(phase);
    }
}

static inline void writeStereoFrame(int16_t *buf, int idx, int16_t sample) {
    if (gOutChan == CH_LEFT) {
        buf[idx * 2]     = sample;
        buf[idx * 2 + 1] = 0;
    } else if (gOutChan == CH_RIGHT) {
        buf[idx * 2]     = 0;
        buf[idx * 2 + 1] = sample;
    } else {
        buf[idx * 2]     = sample;
        buf[idx * 2 + 1] = sample;
    }
}

static void pollAudio() {
    if (gPlayMode == PLAY_IDLE || !gI2sReady) return;

    static int16_t stereoBuf[128 * 2];
    const uint32_t now = millis();
    digitalWrite(STATUS_LED_PIN, HIGH);

    if (gPlayMode == PLAY_TONE) {
        if ((int32_t)(now - (gPlayStartMs + gPlayDurMs)) >= 0) {
            stopPlayback();
            return;
        }
        const float scale = (gPlayVol * 0.01f) * 28000.0f;
        const float inc   = (TWO_PI_F * gCurFreq) / (float)gSampleRate;
        for (int i = 0; i < 128; i++) {
            int16_t s = (int16_t)(nextWaveSample(gWaveType, gPhase) * scale);
            gPhase += inc;
            if (gPhase >= TWO_PI_F) gPhase -= TWO_PI_F;
            writeStereoFrame(stereoBuf, i, s);
        }
        size_t written = 0;
        i2s_write(SPK_I2S_PORT, stereoBuf, sizeof(stereoBuf), &written, pdMS_TO_TICKS(15));
        return;
    }

    if (gPlayMode == PLAY_SWEEP) {
        uint32_t elapsed = now - gPlayStartMs;
        if (elapsed >= gPlayDurMs) {
            stopPlayback();
            return;
        }
        float progress = (float)elapsed / (float)gPlayDurMs;
        if (progress > 1.0f) progress = 1.0f;
        // Quet logarit cho cam giac tai nguoi muot hon
        float ratio = (gSweepStart > 0.0f && gSweepEnd > 0.0f)
                          ? powf(gSweepEnd / gSweepStart, progress)
                          : 1.0f;
        gCurFreq = gSweepStart * ratio;
        const float scale = (gPlayVol * 0.01f) * 26000.0f;
        const float inc   = (TWO_PI_F * gCurFreq) / (float)gSampleRate;
        for (int i = 0; i < 128; i++) {
            int16_t s = (int16_t)(sinf(gPhase) * scale);
            gPhase += inc;
            if (gPhase >= TWO_PI_F) gPhase -= TWO_PI_F;
            writeStereoFrame(stereoBuf, i, s);
        }
        size_t written = 0;
        i2s_write(SPK_I2S_PORT, stereoBuf, sizeof(stereoBuf), &written, pdMS_TO_TICKS(15));
        return;
    }

    if (gPlayMode == PLAY_MELODY) {
        if (!gMelodyNotes || gMelodyIdx >= gMelodyLen) {
            stopPlayback();
            return;
        }
        if ((int32_t)(now - gNoteEndMs) >= 0) {
            gMelodyIdx++;
            if (gMelodyIdx >= gMelodyLen) {
                stopPlayback();
                return;
            }
            gCurFreq   = (float)gMelodyNotes[gMelodyIdx].freqHz;
            gNoteEndMs = now + gMelodyNotes[gMelodyIdx].durMs;
            gPhase     = 0.0f;
        }
        const float scale = (gMasterVol * 0.01f) * 26000.0f;
        if (gCurFreq <= 1.0f) {
            memset(stereoBuf, 0, sizeof(stereoBuf));
        } else {
            const float inc = (TWO_PI_F * gCurFreq) / (float)gSampleRate;
            for (int i = 0; i < 128; i++) {
                int16_t s = (int16_t)(sinf(gPhase) * scale);
                gPhase += inc;
                if (gPhase >= TWO_PI_F) gPhase -= TWO_PI_F;
                writeStereoFrame(stereoBuf, i, s);
            }
        }
        size_t written = 0;
        i2s_write(SPK_I2S_PORT, stereoBuf, sizeof(stereoBuf), &written, pdMS_TO_TICKS(15));
        return;
    }

    if (gPlayMode == PLAY_WAV) {
        if (!gWavBuf || gWavPlayPos >= gWavLenSamples) {
            stopPlayback();
            return;
        }
        const float volScale = (float)gMasterVol / 100.0f;
        int n = 0;
        while (n < 128 && gWavPlayPos < gWavLenSamples) {
            int32_t v = (int32_t)((float)gWavBuf[gWavPlayPos++] * volScale);
            if (v > 32767) v = 32767;
            if (v < -32768) v = -32768;
            writeStereoFrame(stereoBuf, n, (int16_t)v);
            n++;
        }
        while (n < 128) {
            writeStereoFrame(stereoBuf, n, 0);
            n++;
        }
        size_t written = 0;
        i2s_write(SPK_I2S_PORT, stereoBuf, sizeof(stereoBuf), &written, pdMS_TO_TICKS(20));
        return;
    }
}

// ============================================================================
// TELEMETRY & XU LY LENH SERIAL
// ============================================================================
static void sendTelemetry() {
    Serial.printf(
        "TEL:{\"fw\":\"%s\",\"playing\":%s,\"mode\":\"%s\",\"wave\":\"%s\","
        "\"freq\":%.1f,\"vol\":%u,\"rate\":%lu,\"sd\":\"%s\",\"ch\":\"%s\","
        "\"bclk\":%d,\"lrc\":%d,\"din\":%d,\"sd_pin\":%d,\"swapped\":%s,"
        "\"i2s\":%s,\"wav_samples\":%u,\"wav_rate\":%lu,\"heap\":%lu,\"up\":%lu}\n",
        FW_VERSION,
        (gPlayMode != PLAY_IDLE) ? "true" : "false",
        playModeStr(gPlayMode),
        waveStr(gWaveType),
        gCurFreq,
        gMasterVol,
        (unsigned long)gSampleRate,
        sdModeStr(gSdMode),
        chanStr(gOutChan),
        gBclkPin, gLrcPin, gDinPin, gSdPin,
        gClkSwapped ? "true" : "false",
        gI2sReady ? "true" : "false",
        (unsigned int)gWavLenSamples,
        (unsigned long)gWavRate,
        (unsigned long)ESP.getFreeHeap(),
        (unsigned long)millis()
    );
}

static bool isValidRate(uint32_t r) {
    return (r == 8000 || r == 16000 || r == 22050 || r == 24000 ||
            r == 32000 || r == 44100 || r == 48000);
}

static void startMelody(const char *name) {
    if (strcasecmp(name, "BOOT") == 0) {
        gMelodyNotes = MELODY_BOOT;
        gMelodyLen   = sizeof(MELODY_BOOT) / sizeof(MELODY_BOOT[0]);
    } else if (strcasecmp(name, "SCALE") == 0) {
        gMelodyNotes = MELODY_SCALE;
        gMelodyLen   = sizeof(MELODY_SCALE) / sizeof(MELODY_SCALE[0]);
    } else if (strcasecmp(name, "CHIME") == 0) {
        gMelodyNotes = MELODY_CHIME;
        gMelodyLen   = sizeof(MELODY_CHIME) / sizeof(MELODY_CHIME[0]);
    } else if (strcasecmp(name, "HAPPY") == 0) {
        gMelodyNotes = MELODY_HAPPY;
        gMelodyLen   = sizeof(MELODY_HAPPY) / sizeof(MELODY_HAPPY[0]);
    } else if (strcasecmp(name, "ALERT") == 0) {
        gMelodyNotes = MELODY_ALERT;
        gMelodyLen   = sizeof(MELODY_ALERT) / sizeof(MELODY_ALERT[0]);
    } else {
        Serial.printf("ACK:{\"cmd\":\"MELODY\",\"ok\":false,\"err\":\"UNKNOWN_%s\"}\n", name);
        return;
    }

    strncpy(gMelodyName, name, sizeof(gMelodyName) - 1);
    gMelodyName[sizeof(gMelodyName) - 1] = '\0';
    gMelodyIdx = 0;
    gCurFreq   = (float)gMelodyNotes[0].freqHz;
    gNoteEndMs = millis() + gMelodyNotes[0].durMs;
    gPhase     = 0.0f;
    gPlayMode  = PLAY_MELODY;
    Serial.printf("ACK:{\"cmd\":\"MELODY\",\"ok\":true,\"name\":\"%s\"}\n", gMelodyName);
}

static void handleCommand(char *line) {
    // Cat khoang trang dau/cuoi
    while (*line == ' ' || *line == '\t') line++;
    size_t len = strlen(line);
    while (len > 0 && (line[len - 1] == '\r' || line[len - 1] == '\n' || line[len - 1] == ' ')) {
        line[--len] = '\0';
    }
    if (len == 0) return;

    if (strcasecmp(line, "PING") == 0) {
        Serial.printf("ACK:{\"cmd\":\"PING\",\"ok\":true,\"fw\":\"%s\"}\n", FW_VERSION);
        sendTelemetry();
        return;
    }

    if (strcasecmp(line, "STATUS") == 0) {
        sendTelemetry();
        return;
    }

    if (strcasecmp(line, "STOP") == 0) {
        stopPlayback();
        Serial.println("ACK:{\"cmd\":\"STOP\",\"ok\":true}");
        sendTelemetry();
        return;
    }

    if (strncasecmp(line, "VOL:", 4) == 0) {
        int v = atoi(line + 4);
        if (v < 0) v = 0;
        if (v > 100) v = 100;
        gMasterVol = (uint8_t)v;
        gPlayVol   = gMasterVol;
        Serial.printf("ACK:{\"cmd\":\"VOL\",\"ok\":true,\"vol\":%u}\n", gMasterVol);
        return;
    }

    if (strncasecmp(line, "RATE:", 5) == 0) {
        uint32_t r = (uint32_t)atol(line + 5);
        if (!isValidRate(r)) {
            Serial.println("ACK:{\"cmd\":\"RATE\",\"ok\":false,\"err\":\"UNSUPPORTED_RATE\"}");
            return;
        }
        stopPlayback();
        bool ok = initI2s(r);
        Serial.printf("ACK:{\"cmd\":\"RATE\",\"ok\":%s,\"rate\":%lu}\n", ok ? "true" : "false", (unsigned long)gSampleRate);
        sendTelemetry();
        return;
    }

    if (strncasecmp(line, "SD:", 3) == 0) {
        const char *arg = line + 3;
        if (strcasecmp(arg, "HIGH") == 0) applySdMode(SD_HIGH);
        else if (strcasecmp(arg, "LOW") == 0) applySdMode(SD_LOW);
        else applySdMode(SD_FLOAT);
        Serial.printf("ACK:{\"cmd\":\"SD\",\"ok\":true,\"sd\":\"%s\"}\n", sdModeStr(gSdMode));
        sendTelemetry();
        return;
    }

    if (strncasecmp(line, "CH:", 3) == 0) {
        const char *arg = line + 3;
        if (strcasecmp(arg, "LEFT") == 0) gOutChan = CH_LEFT;
        else if (strcasecmp(arg, "RIGHT") == 0) gOutChan = CH_RIGHT;
        else gOutChan = CH_BOTH;
        Serial.printf("ACK:{\"cmd\":\"CH\",\"ok\":true,\"ch\":\"%s\"}\n", chanStr(gOutChan));
        sendTelemetry();
        return;
    }

    if (strcasecmp(line, "SWAP_CLK") == 0) {
        stopPlayback();
        int tmp = gBclkPin;
        gBclkPin = gLrcPin;
        gLrcPin = tmp;
        gClkSwapped = !gClkSwapped;
        bool ok = initI2s(gSampleRate);
        Serial.printf("ACK:{\"cmd\":\"SWAP_CLK\",\"ok\":%s,\"bclk\":%d,\"lrc\":%d}\n",
                      ok ? "true" : "false", gBclkPin, gLrcPin);
        sendTelemetry();
        return;
    }

    if (strncasecmp(line, "TONE:", 5) == 0) {
        // Format: TONE:<freq>:<dur_ms>[:<wave>[:<vol>]]
        char *p1 = line + 5;
        char *p2 = strchr(p1, ':');
        if (!p2) {
            Serial.println("ACK:{\"cmd\":\"TONE\",\"ok\":false,\"err\":\"BAD_ARGS\"}");
            return;
        }
        *p2++ = '\0';
        char *p3 = strchr(p2, ':');
        char *p4 = nullptr;
        if (p3) {
            *p3++ = '\0';
            p4 = strchr(p3, ':');
            if (p4) *p4++ = '\0';
        }

        float freq = atof(p1);
        uint32_t dur = (uint32_t)atol(p2);
        if (freq < 40.0f) freq = 40.0f;
        if (freq > 12000.0f) freq = 12000.0f;
        if (dur < 30) dur = 30;
        if (dur > 30000) dur = 30000;

        WaveType w = WAVE_SINE;
        if (p3 && *p3) {
            if (strcasecmp(p3, "SQUARE") == 0) w = WAVE_SQUARE;
            else if (strcasecmp(p3, "TRIANGLE") == 0) w = WAVE_TRIANGLE;
            else if (strcasecmp(p3, "NOISE") == 0) w = WAVE_NOISE;
        }
        uint8_t vol = gMasterVol;
        if (p4 && *p4) {
            int iv = atoi(p4);
            if (iv < 0) iv = 0;
            if (iv > 100) iv = 100;
            vol = (uint8_t)iv;
        }

        gCurFreq     = freq;
        gWaveType    = w;
        gPlayVol     = vol;
        gPlayStartMs = millis();
        gPlayDurMs   = dur;
        gPhase       = 0.0f;
        gPlayMode    = PLAY_TONE;

        Serial.printf("ACK:{\"cmd\":\"TONE\",\"ok\":true,\"freq\":%.1f,\"dur\":%lu,\"wave\":\"%s\",\"vol\":%u}\n",
                      gCurFreq, (unsigned long)gPlayDurMs, waveStr(gWaveType), gPlayVol);
        return;
    }

    if (strncasecmp(line, "SWEEP:", 6) == 0) {
        // Format: SWEEP:<f_start>:<f_end>:<dur_ms>[:<vol>]
        char *p1 = line + 6;
        char *p2 = strchr(p1, ':');
        char *p3 = p2 ? strchr(p2 + 1, ':') : nullptr;
        if (!p2 || !p3) {
            Serial.println("ACK:{\"cmd\":\"SWEEP\",\"ok\":false,\"err\":\"BAD_ARGS\"}");
            return;
        }
        *p2++ = '\0';
        *p3++ = '\0';
        char *p4 = strchr(p3, ':');
        if (p4) *p4++ = '\0';

        float fs = atof(p1);
        float fe = atof(p2);
        uint32_t dur = (uint32_t)atol(p3);
        if (fs < 40.0f) fs = 40.0f;
        if (fe < 40.0f) fe = 40.0f;
        if (fs > 12000.0f) fs = 12000.0f;
        if (fe > 12000.0f) fe = 12000.0f;
        if (dur < 200) dur = 200;
        if (dur > 30000) dur = 30000;

        uint8_t vol = gMasterVol;
        if (p4 && *p4) {
            int iv = atoi(p4);
            if (iv < 0) iv = 0;
            if (iv > 100) iv = 100;
            vol = (uint8_t)iv;
        }

        gSweepStart  = fs;
        gSweepEnd    = fe;
        gCurFreq     = fs;
        gPlayVol     = vol;
        gPlayStartMs = millis();
        gPlayDurMs   = dur;
        gPhase       = 0.0f;
        gPlayMode    = PLAY_SWEEP;

        Serial.printf("ACK:{\"cmd\":\"SWEEP\",\"ok\":true,\"start\":%.1f,\"end\":%.1f,\"dur\":%lu}\n",
                      gSweepStart, gSweepEnd, (unsigned long)gPlayDurMs);
        return;
    }

    if (strncasecmp(line, "MELODY:", 7) == 0) {
        startMelody(line + 7);
        return;
    }

    if (strncasecmp(line, "WAV_BEGIN:", 10) == 0) {
        // Format: WAV_BEGIN:<rate>:<num_samples>
        stopPlayback();
        freeWavBuffer();

        char *p1 = line + 10;
        char *p2 = strchr(p1, ':');
        if (!p2) {
            Serial.println("ACK:{\"cmd\":\"WAV_BEGIN\",\"ok\":false,\"err\":\"BAD_ARGS\"}");
            return;
        }
        *p2++ = '\0';
        uint32_t rate = (uint32_t)atol(p1);
        size_t reqSamples = (size_t)atol(p2);
        if (!isValidRate(rate)) rate = 16000;

        // Giu lai it nhat 45 KB heap an toan cho ESP32 thuong
        size_t freeHeap = ESP.getFreeHeap();
        size_t safeBytes = (freeHeap > 50000) ? (freeHeap - 45000) : 0;
        size_t maxBlock  = heap_caps_get_largest_free_block(MALLOC_CAP_8BIT);
        if (safeBytes > maxBlock) safeBytes = maxBlock;
        size_t maxSamples = safeBytes / sizeof(int16_t);
        if (maxSamples > 64000) maxSamples = 64000; // Toi da ~128KB (4s @ 16kHz / 8s @ 8kHz)

        if (reqSamples > maxSamples) reqSamples = maxSamples;
        if (reqSamples < 64) {
            Serial.printf("ACK:{\"cmd\":\"WAV_BEGIN\",\"ok\":false,\"err\":\"NO_RAM\",\"heap\":%lu}\n",
                          (unsigned long)freeHeap);
            return;
        }

        gWavBuf = (int16_t *)malloc(reqSamples * sizeof(int16_t));
        if (!gWavBuf) {
            Serial.println("ACK:{\"cmd\":\"WAV_BEGIN\",\"ok\":false,\"err\":\"MALLOC_FAIL\"}");
            return;
        }
        gWavCapSamples = reqSamples;
        gWavLenSamples = 0;
        gWavPlayPos    = 0;
        gWavRate       = rate;
        Serial.printf("ACK:{\"cmd\":\"WAV_BEGIN\",\"ok\":true,\"cap\":%u,\"rate\":%lu}\n",
                      (unsigned int)gWavCapSamples, (unsigned long)gWavRate);
        return;
    }

    if (strncasecmp(line, "WAV_DATA:", 9) == 0) {
        if (!gWavBuf) {
            Serial.println("ACK:{\"cmd\":\"WAV_DATA\",\"ok\":false,\"err\":\"NO_BUF\"}");
            return;
        }
        static uint8_t decBuf[1024];
        size_t nBytes = base64Decode(line + 9, decBuf, sizeof(decBuf));
        size_t nSamples = nBytes / 2;
        size_t space = (gWavCapSamples > gWavLenSamples) ? (gWavCapSamples - gWavLenSamples) : 0;
        if (nSamples > space) nSamples = space;
        if (nSamples > 0) {
            memcpy(gWavBuf + gWavLenSamples, decBuf, nSamples * 2);
            gWavLenSamples += nSamples;
        }
        Serial.printf("ACK:{\"cmd\":\"WAV_DATA\",\"ok\":true,\"len\":%u,\"cap\":%u}\n",
                      (unsigned int)gWavLenSamples, (unsigned int)gWavCapSamples);
        return;
    }

    if (strcasecmp(line, "WAV_PLAY") == 0) {
        if (!gWavBuf || gWavLenSamples == 0) {
            Serial.println("ACK:{\"cmd\":\"WAV_PLAY\",\"ok\":false,\"err\":\"EMPTY\"}");
            return;
        }
        stopPlayback();
        if (gSampleRate != gWavRate) {
            initI2s(gWavRate);
        }
        gWavPlayPos = 0;
        gPlayMode   = PLAY_WAV;
        Serial.printf("ACK:{\"cmd\":\"WAV_PLAY\",\"ok\":true,\"samples\":%u,\"rate\":%lu}\n",
                      (unsigned int)gWavLenSamples, (unsigned long)gWavRate);
        return;
    }

    if (strcasecmp(line, "WAV_CLEAR") == 0) {
        stopPlayback();
        freeWavBuffer();
        Serial.println("ACK:{\"cmd\":\"WAV_CLEAR\",\"ok\":true}");
        sendTelemetry();
        return;
    }

    Serial.printf("ACK:{\"cmd\":\"UNKNOWN\",\"ok\":false,\"raw\":\"%s\"}\n", line);
}

static void pollSerial() {
    while (Serial.available() > 0) {
        char c = (char)Serial.read();
        if (c == '\n') {
            gRxLine[gRxLen] = '\0';
            handleCommand(gRxLine);
            gRxLen = 0;
        } else if (c != '\r') {
            if (gRxLen + 1 < sizeof(gRxLine)) {
                gRxLine[gRxLen++] = c;
            }
        }
    }
}

// ============================================================================
// ARDUINO ENTRYPOINT
// ============================================================================
void setup() {
    pinMode(STATUS_LED_PIN, OUTPUT);
    digitalWrite(STATUS_LED_PIN, LOW);

    Serial.setRxBufferSize(4096);
    Serial.begin(115200);
    delay(150);

    applySdMode(SD_FLOAT);
    initI2s(gSampleRate);

    // Nhay LED 2 lan bao boot thanh cong
    for (int i = 0; i < 2; i++) {
        digitalWrite(STATUS_LED_PIN, HIGH);
        delay(80);
        digitalWrite(STATUS_LED_PIN, LOW);
        delay(80);
    }

    Serial.printf("READY:{\"fw\":\"%s\",\"bclk\":%d,\"lrc\":%d,\"din\":%d,\"sd_pin\":%d}\n",
                  FW_VERSION, gBclkPin, gLrcPin, gDinPin, gSdPin);
    sendTelemetry();
}

void loop() {
    pollSerial();
    pollAudio();

    uint32_t now = millis();
    if (now - gLastTelMs >= 500) {
        gLastTelMs = now;
        sendTelemetry();
    }
}
