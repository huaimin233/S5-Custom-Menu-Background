.syntax unified
.cpu cortex-a9
.thumb

.section .row_entry,"ax"
.global menu_queue_probe
.thumb_func
menu_queue_probe:
    push {r4-r7, lr}
    sub sp, #20
    mov r4, r0
    mov r5, r1
    ldr r6, [sp, #48]
    ldrd r7, r12, [sp, #40]
    strd r7, r12, [sp]
    str r6, [sp, #8]
    movw r12, #0x7aa7
    movt r12, #0x0739
    blx r12
    str r0, [sp, #12]
    mov r0, r4
    mov r1, r5
    mov r2, r6
    ldr r3, [sp, #4]
    bl queue_probe_row
    ldr r0, [sp, #12]
    add sp, #20
    pop {r4-r7, pc}

.section .clear_entry,"ax"
.global menu_clear_probe
.thumb_func
menu_clear_probe:
    push {r4, r5, r6, lr}
    mov r4, r0
    mov r5, r1
    movw r12, #0x2c41
    movt r12, #0x0737
    blx r12
    mov r0, r4
    mov r1, r5
    bl queue_probe_clear
    pop {r4, r5, r6, pc}

.section .sidebar_entry,"ax"
.global menu_sidebar_probe
.thumb_func
menu_sidebar_probe:
    push {r4-r7, lr}
    sub sp, #12
    mov r4, r0
    mov r5, r1
    mov r6, r2
    mov r7, r3
    ldr r12, [sp, #32]
    str r12, [sp, #0]
    ldr r12, [sp, #36]
    str r12, [sp, #4]
    movw r12, #0x902f
    movt r12, #0x0733
    blx r12
    str r0, [sp, #8]
    mov r0, r4
    mov r1, r5
    mov r2, r6
    mov r3, r7
    bl queue_probe_sidebar
    ldr r0, [sp, #8]
    add sp, #12
    pop {r4-r7, pc}

.section .text.page_entry,"ax"
.global menu_page_probe
.thumb_func
menu_page_probe:
    push {r0-r3, r4, lr}
    bl queue_probe_page_begin
    pop {r0-r3}
    sub sp, #8
    ldr r12, [sp, #16]
    str r12, [sp, #0]
    movw r12, #0xd355
    movt r12, #0x0736
    blx r12
    str r0, [sp, #4]
    bl queue_probe_page_end
    ldr r0, [sp, #4]
    add sp, #8
    pop {r4, pc}

.section .note.GNU-stack,"",%progbits
