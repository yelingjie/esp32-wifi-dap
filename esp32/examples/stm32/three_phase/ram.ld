ENTRY(wave_main)
MEMORY { RAM (rwx) : ORIGIN = 0x20010000, LENGTH = 64K }
SECTIONS {
  .text : { *(.text*) *(.rodata*) } > RAM
  .data : { *(.data*) } > RAM
  .bss (NOLOAD) : { *(.bss*) *(COMMON) } > RAM
}
