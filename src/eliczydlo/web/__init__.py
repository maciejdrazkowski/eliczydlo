"""Strona `https://eliczydlo.kowalski.example`.

Cienka powłoka HTTP nad `klienci/polecenia.py` i `uslugi/kolejka`: strona
niczego nie liczy (reguły 11–16 testu architektury), operacje sieciowe
tylko zleca workerowi, a konta, sesje i dziennik logowań trzyma
`eliczydlo.konta` (`web.db`). Fabryka aplikacji: `aplikacja.utworz_aplikacje`.
"""
