/**
 ********************************************************************
 * @file    main.c
 * @brief   Firmware entry. The alive line stops in a buffer until a
 *          board UART driver replaces Heartbeat_Sink.
 *
 *********************************************************************
 */

/* Includes ------------------------------------------------------------------*/
#include "heartbeat.h"

/* Private constants ---------------------------------------------------------*/

/* Private types -------------------------------------------------------------*/

/* Private values ------------------------------------------------------------*/
static volatile char s_lastLine[HEARTBEAT_LINE_MAX];

/* Private functions declaration ---------------------------------------------*/
static void Heartbeat_Sink(const char *line);

/* Exported functions definition ---------------------------------------------*/
/**
 * @brief Firmware entry.
 * @return Never returns. The type is int so the C runtime can link it.
 */
int main(void)
{
    Heartbeat_Init();
    while (1) {
        uint32_t tick;
        char line[HEARTBEAT_LINE_MAX];

        tick = Heartbeat_Tick();
        if (Heartbeat_FormatAlive(line, HEARTBEAT_LINE_MAX, tick) == HEARTBEAT_SUCCESS) {
            Heartbeat_Sink(line);
        }
    }
}

/* Private functions definition ----------------------------------------------*/
/**
 * @brief Keep the latest alive line.
 * @param line NUL-terminated text. Replace this with the board UART.
 */
static void Heartbeat_Sink(const char *line)
{
    uint32_t index;

    if (line == NULL) {
        return;
    }

    for (index = 0; (line[index] != '\0') && ((index + 1U) < HEARTBEAT_LINE_MAX); index++) {
        s_lastLine[index] = line[index];
    }
    s_lastLine[index] = '\0';
}
