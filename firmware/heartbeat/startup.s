    .syntax unified
    .cpu cortex-m3
    .thumb

    .global Reset_Handler
    .global Default_Handler

    .section .text.Reset_Handler
    .thumb_func
    .type Reset_Handler, %function
Reset_Handler:
    ldr r0, =_sdata
    ldr r1, =_edata
    ldr r2, =_sidata
copy_loop:
    cmp r0, r1
    bhs copy_done
    ldr r3, [r2], #4
    str r3, [r0], #4
    b copy_loop
copy_done:
    ldr r0, =_sbss
    ldr r1, =_ebss
    movs r2, #0
zero_loop:
    cmp r0, r1
    bhs zero_done
    str r2, [r0], #4
    b zero_loop
zero_done:
    bl main
hang:
    b hang

    .thumb_func
    .type Default_Handler, %function
Default_Handler:
    b Default_Handler

    .section .isr_vector, "a", %progbits
    .global g_pfnVectors
    .type g_pfnVectors, %object
g_pfnVectors:
    .word _estack
    .word Reset_Handler
    .word NMI_Handler
    .word HardFault_Handler
    .word MemManage_Handler
    .word BusFault_Handler
    .word UsageFault_Handler
    .word 0
    .word 0
    .word 0
    .word 0
    .word SVC_Handler
    .word DebugMon_Handler
    .word 0
    .word PendSV_Handler
    .word SysTick_Handler

    .weak NMI_Handler
    .set NMI_Handler, Default_Handler
    .weak HardFault_Handler
    .set HardFault_Handler, Default_Handler
    .weak MemManage_Handler
    .set MemManage_Handler, Default_Handler
    .weak BusFault_Handler
    .set BusFault_Handler, Default_Handler
    .weak UsageFault_Handler
    .set UsageFault_Handler, Default_Handler
    .weak SVC_Handler
    .set SVC_Handler, Default_Handler
    .weak DebugMon_Handler
    .set DebugMon_Handler, Default_Handler
    .weak PendSV_Handler
    .set PendSV_Handler, Default_Handler
    .weak SysTick_Handler
    .set SysTick_Handler, Default_Handler
