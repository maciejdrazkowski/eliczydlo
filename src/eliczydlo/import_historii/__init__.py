"""Import historii z innego programu.

Najmniejsza wersja: faktury z plików XML FA(3) v1-0E do rejestru
`faktura_import` (migracja 0055). Zawsze podgląd do zatwierdzenia, duplikaty
po numerze i NIP-ie nabywcy, kopia pliku w `katalog_zalacznikow/import-historii/`,
wpis w `dziennik_zdarzen`. Dalsze źródła (JPK_V7M, JPK_PKPIR, profile CSV
banków) mają własne moduły, kiedy przyjdzie ich kolej.
"""
