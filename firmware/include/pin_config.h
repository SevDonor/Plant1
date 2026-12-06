#pragma once

/**
 * ============================================================================
 * A.PLANT — ESP32-S3-WROOM-1-N16R8 PIN & NETWORK DEFAULTS (v2.2 · Wi-Fi + PSRAM Safe)
 * ============================================================================
 * Hang ben TRAI (ESP32-S3-DevKitC-1):
 *   Pin 4  -> GPIO 4  : INMP441 WS   (I2S_NUM_0)
 *   Pin 5  -> GPIO 5  : INMP441 SCK  (I2S_NUM_0)
 *   Pin 6  -> GPIO 6  : INMP441 SD   (I2S_NUM_0)
 *   Pin 8  -> GPIO 15 : MAX98357A LRCLK (I2S_NUM_1, Digital - an toan Wi-Fi)
 *   Pin 9  -> GPIO 16 : MAX98357A BCLK  (I2S_NUM_1, Digital - an toan Wi-Fi)
 *   Pin 10 -> GPIO 17 : MAX98357A DIN   (I2S_NUM_1, Digital - an toan Wi-Fi)
 *   Pin 11 -> GPIO 18 : MAX98357A SD    (Digital - an toan Wi-Fi)
 *   I2C0   -> GPIO 11/12 (qua build_flags) hoặc 8/9: OLED1, MPU6050, AHT20/BMP280, BH1750 (tin hieu so, an toan Wi-Fi)
 *   Pin 16 -> GPIO 10 : MPU6050 INT
 *
 * Hang ben PHAI (ESP32-S3-DevKitC-1):
 *   Pin 41 -> GPIO 1  : Capacitive Soil Moisture Analog (ADC1_CH0 - an toan Wi-Fi)
 *   Pin 38 -> GPIO 41 : I2C Bus 1 SDA (OLED2)
 *   Pin 39 -> GPIO 42 : I2C Bus 1 SCL (OLED2)
 *   Pin 35 -> GPIO 38 : XKC-Y25 Water Level OUT (Digital IN)
 *   Pin 28 -> GPIO 47 : Pump Control -> R1 (220-330R) -> PC817 -> MOSFET Q1
 *   Pin 27 -> GPIO 21 : Status LED (heartbeat)
 *   Pin 44 -> GND     : Chung mass voi nguon 5V / mini560 / loa / bom (KHONG cam Pin 43 TX!)
 * ============================================================================
 */

// --- I2C Bus 0 (Wire) ---
#ifndef I2C_SDA_PIN
#define I2C_SDA_PIN 8
#endif
#ifndef I2C_SCL_PIN
#define I2C_SCL_PIN 9
#endif

// --- I2C Bus 1 (Wire1) ---
#ifndef OLED2_SDA_PIN
#define OLED2_SDA_PIN 41
#endif
#ifndef OLED2_SCL_PIN
#define OLED2_SCL_PIN 42
#endif

// --- MPU6050 Interrupt ---
#ifndef MPU_INT_PIN
#define MPU_INT_PIN 10
#endif

// --- Micro INMP441 (I2S_NUM_0 RX) ---
#ifndef MIC_WS_PIN
#define MIC_WS_PIN 4
#endif
#ifndef MIC_SCK_PIN
#define MIC_SCK_PIN 5
#endif
#ifndef MIC_SD_PIN
#define MIC_SD_PIN 6
#endif

// --- Loa MAX98357A (I2S_NUM_1 TX) ---
#ifndef SPK_LRCLK_PIN
#define SPK_LRCLK_PIN 15
#endif
#ifndef SPK_BCLK_PIN
#define SPK_BCLK_PIN 16
#endif
#ifndef SPK_DIN_PIN
#define SPK_DIN_PIN 17
#endif
#ifndef SPK_SD_PIN
#define SPK_SD_PIN 18
#endif

// --- Cum Tuoi Nuoc & Trang Thai (hang ben phai) ---
#ifndef SOIL_ADC_PIN
#define SOIL_ADC_PIN 1
#endif
#ifndef WATER_LEVEL_PIN
#define WATER_LEVEL_PIN 38
#endif
#ifndef PUMP_RELAY_PIN
#define PUMP_RELAY_PIN 47
#endif
#ifndef STATUS_LED_PIN
#define STATUS_LED_PIN 21
#endif

// ============================================================================
// COMPILE-TIME SAFETY GUARDS (ESP32-S3-WROOM-1-N16R8 + Wi-Fi)
// ============================================================================
namespace aplant_pins {
constexpr bool isAdc1Pin(int p) {
    return (p >= 1 && p <= 10);
}
constexpr bool isOctalPsramPin(int p) {
    return (p >= 33 && p <= 37);
}
constexpr bool isFlashPin(int p) {
    return (p >= 26 && p <= 32);
}
constexpr bool isCriticalStrappingPin(int p) {
    return (p == 0 || p == 45 || p == 46);
}
constexpr bool isUart0Pin(int p) {
    return (p == 43 || p == 44);
}
constexpr bool isSafeGeneralPin(int p) {
    return !isOctalPsramPin(p) && !isFlashPin(p) && !isCriticalStrappingPin(p) && !isUart0Pin(p);
}
} // namespace aplant_pins

// Soil sensor MUST be on ADC1 (GPIO 1..10) so Wi-Fi never blocks analogRead()
static_assert(aplant_pins::isAdc1Pin(SOIL_ADC_PIN),
              "SOIL_ADC_PIN must be an ADC1 pin (GPIO 1..10) for Wi-Fi compatibility!");
static_assert(aplant_pins::isSafeGeneralPin(I2C_SDA_PIN),     "I2C_SDA_PIN conflicts with reserved ESP32-S3-N16R8 pin!");
static_assert(aplant_pins::isSafeGeneralPin(I2C_SCL_PIN),     "I2C_SCL_PIN conflicts with reserved ESP32-S3-N16R8 pin!");
static_assert(aplant_pins::isSafeGeneralPin(OLED2_SDA_PIN),   "OLED2_SDA_PIN conflicts with reserved ESP32-S3-N16R8 pin!");
static_assert(aplant_pins::isSafeGeneralPin(OLED2_SCL_PIN),   "OLED2_SCL_PIN conflicts with reserved ESP32-S3-N16R8 pin!");
static_assert(aplant_pins::isSafeGeneralPin(MPU_INT_PIN),     "MPU_INT_PIN conflicts with reserved ESP32-S3-N16R8 pin!");
static_assert(aplant_pins::isSafeGeneralPin(MIC_WS_PIN),      "MIC_WS_PIN conflicts with reserved ESP32-S3-N16R8 pin!");
static_assert(aplant_pins::isSafeGeneralPin(MIC_SCK_PIN),     "MIC_SCK_PIN conflicts with reserved ESP32-S3-N16R8 pin!");
static_assert(aplant_pins::isSafeGeneralPin(MIC_SD_PIN),      "MIC_SD_PIN conflicts with reserved ESP32-S3-N16R8 pin!");
static_assert(aplant_pins::isSafeGeneralPin(SPK_LRCLK_PIN),   "SPK_LRCLK_PIN conflicts with reserved ESP32-S3-N16R8 pin!");
static_assert(aplant_pins::isSafeGeneralPin(SPK_BCLK_PIN),    "SPK_BCLK_PIN conflicts with reserved ESP32-S3-N16R8 pin!");
static_assert(aplant_pins::isSafeGeneralPin(SPK_DIN_PIN),     "SPK_DIN_PIN conflicts with reserved ESP32-S3-N16R8 pin!");
static_assert(aplant_pins::isSafeGeneralPin(SPK_SD_PIN),      "SPK_SD_PIN conflicts with reserved ESP32-S3-N16R8 pin!");
static_assert(aplant_pins::isSafeGeneralPin(WATER_LEVEL_PIN), "WATER_LEVEL_PIN conflicts with reserved ESP32-S3-N16R8 pin!");
static_assert(aplant_pins::isSafeGeneralPin(PUMP_RELAY_PIN),  "PUMP_RELAY_PIN conflicts with reserved ESP32-S3-N16R8 pin!");
static_assert(aplant_pins::isSafeGeneralPin(STATUS_LED_PIN),  "STATUS_LED_PIN conflicts with reserved ESP32-S3-N16R8 pin!");

// ============================================================================
// DEFAULT WI-FI HOTSPOT & TCP BRIDGE CONFIG (OVERWRITABLE VIA NVS / WIFI_CFG)
// ============================================================================
#ifndef DEFAULT_WIFI_SSID
#define DEFAULT_WIFI_SSID "APlant_Hotspot_2.4G"
#endif
#ifndef DEFAULT_WIFI_PASS
#define DEFAULT_WIFI_PASS ""
#endif
#ifndef DEFAULT_TCP_HOST
#define DEFAULT_TCP_HOST ""
#endif
#ifndef DEFAULT_TCP_PORT
#define DEFAULT_TCP_PORT 9000
#endif
