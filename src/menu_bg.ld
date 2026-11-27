SECTIONS {
  .sidebar 0x8726102E : SUBALIGN(2) {
    KEEP(*(.sidebar_entry))
  }
  .page 0x87261354 : SUBALIGN(2) {
    KEEP(*(.text.page_entry))
    . = ALIGN(4);
    *(.text*)
    . = ALIGN(4);
    *(.rodata*)
    . = ALIGN(4);
    *(.probe_config)
    . = ALIGN(4);
    *(.probe_state)
  }
  .text 0x87266AA6 : SUBALIGN(2) {
    KEEP(*(.row_entry))
  }
  .clear 0x87266C40 : SUBALIGN(2) {
    KEEP(*(.clear_entry))
  }
  /DISCARD/ : { *(.ARM.exidx*) *(.ARM.extab*) *(.comment) *(.ARM.attributes) }
}
