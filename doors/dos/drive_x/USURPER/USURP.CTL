; DDplus control file for Usurper under SimpleNet (doors/dos/drive_x/USURPER).
; SimpleNet writes DOOR.SYS (COM1) to X:\NODES\NODEn, and run_dos_door.sh
; loads DOSEMU2's FOSSIL driver on COM1 first. Usurper's SYSOP.DOC explains
; every setting (the full list is in SAMPLES.ZIP in the release archive).
;
SYSOPFIRST Sysop
SYSOPLAST SimpleNet
BBSNAME SimpleNet
BBSTYPE DOORSYS
XFOSSIL
STATUS OFF
