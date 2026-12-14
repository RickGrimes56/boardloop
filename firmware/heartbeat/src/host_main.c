/**
 ********************************************************************
 * @file    host_main.c
 * @brief   Host stand-in for the serial port. Prints the same alive
 *          line and waveform rows the firmware would send.
 *
 *********************************************************************
 */

/* Includes ------------------------------------------------------------------*/
#include "heartbeat.h"

#include <stdio.h>

/* Private constants ---------------------------------------------------------*/
#define HOST_MAIN_TICKS                   12

/* Private types -------------------------------------------------------------*/

/* Private values ------------------------------------------------------------*/

/* Private functions declaration ---------------------------------------------*/

/* Exported functions definition ---------------------------------------------*/
/**
 * @brief Print a short serial transcript and exit.
 * @return 0 on success, 1 when a line does not fit.
 */
int main(void)
{
    uint32_t index;

    Heartbeat_Init();
    for (index = 0; index < HOST_MAIN_TICKS; index++) {
        uint32_t tick;
        char line[HEARTBEAT_LINE_MAX];
        T_HeartbeatWave wave;

        tick = Heartbeat_Tick();
        if (Heartbeat_FormatAlive(line, HEARTBEAT_LINE_MAX, tick) != HEARTBEAT_SUCCESS) {
            return 1;
        }
        puts(line);
        Heartbeat_Wave(tick, &wave);
        printf("wave,%d,%d,%d\n", (int)wave.sine, (int)wave.tri, (int)wave.sq);
    }
    return 0;
}

/* Private functions definition ----------------------------------------------*/
