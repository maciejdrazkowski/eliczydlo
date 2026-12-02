"""klienci: warstwa wspólna dla wszystkich powłok programu.

Okno (`gui/**`), wiersz poleceń (`__main__.py`), a także
strona (`web/**`) i proces kolejki (`worker/**`) wołają domenę przez te
same moduły:

- `klienci.polecenia` — adaptery wywołań domenowych o jednolitej
  sygnaturze `polecenie(cfg, conn, *args, kontekst, **kwargs)`
  (przeniesione bez zmiany treści z `gui/polecenia.py`, który zostaje
  reeksportem).
- `klienci.sesja` — otwarcie bazy podmiotu w jednej kolejności dla
  każdego klienta i budowa koperty `Kontekst`.

Ten pakiet nie importuje PySide6 i podlega tym samym regułom testu
architektury co `gui/**` (reguły 1, 2, 3 i 10)."""

from __future__ import annotations
