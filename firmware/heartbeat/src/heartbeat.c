/**
 ********************************************************************
 * @file    heartbeat.c
 * @brief   Heartbeat tick, alive line, and waveform sample.
 *
 *********************************************************************
 */

/* Includes ------------------------------------------------------------------*/
#include "heartbeat.h"

/* Private constants ---------------------------------------------------------*/
#define HEARTBEAT_PREFIX                  "[alive] tick="
#define HEARTBEAT_PREFIX_LEN              13

/* Private types -------------------------------------------------------------*/

/* Private values ------------------------------------------------------------*/
static uint32_t s_tick;
static const int16_t s_sineTable[16] = {
    0, 38, 71, 92, 100, 92, 71, 38,
    0, -38, -71, -92, -100, -92, -71, -38
};

/* Private functions declaration ---------------------------------------------*/
static uint32_t Heartbeat_WriteU32(char *buffer, uint32_t len, uint32_t value);

/* Exported functions definition ---------------------------------------------*/
/**
 * @brief Reset the tick counter.
 */
void Heartbeat_Init(void)
{
    s_tick = 0;
}

/**
 * @brief Advance one tick.
 * @return The new tick, starting at 1.
 */
uint32_t Heartbeat_Tick(void)
{
    s_tick++;
    return s_tick;
}

/**
 * @brief Write the alive line the serial judge looks for.
 * @param buffer Destination buffer.
 * @param len Capacity of buffer, including the NUL.
 * @param tick Tick value to print.
 * @return HEARTBEAT_SUCCESS, or HEARTBEAT_FAILURE if the buffer is too small.
 */
int32_t Heartbeat_FormatAlive(char *buffer, uint32_t len, uint32_t tick)
{
    uint32_t value;
    uint32_t nDigits;
    uint32_t need;
    uint32_t index;

    if (buffer == NULL || len == 0) {
        return HEARTBEAT_FAILURE;
    }

    value = tick;
    nDigits = 0;
    do {
        nDigits++;
        value /= 10U;
    } while ((value != 0U) && (nDigits < 10U));

    need = HEARTBEAT_PREFIX_LEN + nDigits + 1U;
    if (need > len) {
        return HEARTBEAT_FAILURE;
    }

    for (index = 0; index < HEARTBEAT_PREFIX_LEN; index++) {
        buffer[index] = HEARTBEAT_PREFIX[index];
    }
    Heartbeat_WriteU32(&buffer[HEARTBEAT_PREFIX_LEN], nDigits + 1U, tick);
    return HEARTBEAT_SUCCESS;
}

/**
 * @brief Fill one waveform sample from the tick.
 * @param tick Tick count.
 * @param wave Destination. Ignored when NULL.
 */
void Heartbeat_Wave(uint32_t tick, T_HeartbeatWave *wave)
{
    uint32_t phase;

    if (wave == NULL) {
        return;
    }

    wave->sine = s_sineTable[tick % 16U];
    phase = tick % 20U;
    if (phase < 10U) {
        wave->tri = (int16_t)(-100 + (int32_t)phase * 20);
    } else {
        wave->tri = (int16_t)(100 - (int32_t)(phase - 10U) * 20);
    }
    if ((tick % 8U) < 4U) {
        wave->sq = 100;
    } else {
        wave->sq = -100;
    }
}

/* Private functions definition ----------------------------------------------*/
/**
 * @brief Write an unsigned value and a NUL.
 * @param buffer Destination buffer.
 * @param len Capacity of buffer, including the NUL.
 * @param value Value to write.
 * @return Number of digits written, or 0 when the buffer is too small.
 */
static uint32_t Heartbeat_WriteU32(char *buffer, uint32_t len, uint32_t value)
{
    char digits[10];
    uint32_t nDigits;
    uint32_t index;

    nDigits = 0;
    do {
        digits[nDigits] = (char)('0' + (value % 10U));
        nDigits++;
        value /= 10U;
    } while ((value != 0U) && (nDigits < 10U));

    if ((nDigits + 1U) > len) {
        return 0;
    }

    for (index = 0; index < nDigits; index++) {
        buffer[index] = digits[nDigits - 1U - index];
    }
    buffer[nDigits] = '\0';
    return nDigits;
}
