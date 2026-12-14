/**
 ********************************************************************
 * @file    heartbeat.h
 * @brief   Heartbeat tick, alive line, and waveform sample.
 *
 *********************************************************************
 */

/* Define to prevent recursive inclusion -------------------------------------*/
#ifndef HEARTBEAT_H
#define HEARTBEAT_H

/* Includes ------------------------------------------------------------------*/
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Exported constants --------------------------------------------------------*/
#ifndef UNUSED
#define UNUSED(x)                         ((void)(x))
#endif

#define HEARTBEAT_LINE_MAX                64

/**
 * @defgroup heartbeat_return_code
 * @{
 */
#define HEARTBEAT_SUCCESS                 (0)
#define HEARTBEAT_FAILURE                 (-1)

/**
 * @}
 */

/* Exported types ------------------------------------------------------------*/
/**
 * @brief One waveform sample, in the units the serial plot draws.
 */
typedef struct {
    int16_t sine;                         /*!< Sine channel, about -100..100. */
    int16_t tri;                          /*!< Triangle channel. */
    int16_t sq;                           /*!< Square channel, -100 or 100. */
} T_HeartbeatWave;

/* Exported functions --------------------------------------------------------*/
void Heartbeat_Init(void);
uint32_t Heartbeat_Tick(void);
int32_t Heartbeat_FormatAlive(char *buffer, uint32_t len, uint32_t tick);
void Heartbeat_Wave(uint32_t tick, T_HeartbeatWave *wave);

#ifdef __cplusplus
}
#endif

#endif // HEARTBEAT_H
