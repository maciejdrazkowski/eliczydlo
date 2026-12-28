"""Golden z pola: remanent początkowy 2026 (0 zł na 14.07.2026) i eksporty.

Scenariusz: kowalski.example rozpoczyna działalność, a spis z natury
na pierwszy dzień wychodzi 0 zł, więc nie ma żadnej pozycji. Zapis
remanentu to pierwszy wpis księgi 2026. Po zapisie program odświeża
eksporty: `kpir-2026.csv`, `remanenty.csv` i `dziennik-zdarzen.jsonl`.
Wzorce tych plików leżą w `dane/` obok tego pliku.

Dlaczego oczekiwany wynik jest poprawny: eksporty są deterministyczne (ten
sam stan bazy daje bajt w bajt ten sam plik, patrz docstring
`kpir/eksport.py`), a remanent zerowy jest dopuszczalny (spis z natury
może nie mieć żadnej pozycji), więc wiersz księgi ma zero w każdej kolumnie
kwot. Test woła produkcyjną drogę
`uslugi.kpir.zapisz_remanent_i_eksportuj`, czyli tę samą, którą używają CLI
i okno (reguła twarda 4 AGENTS.md).

Zmiana w eksportach (kolejność albo nazwa kolumny, znak liczby, opis
wiersza, treść wpisu dziennika) zaczerwieni ten test.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from eliczydlo.core.kontekst import Kontekst
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.golden_pole.przypadki_pola import DANE, NIP_FIRMY

#: Oczekiwany wpis dziennika bez znacznika czasu: ten zależy od chwili biegu
#: i test go nie porównuje z nowym zapisem.
_ZAPIS_DZIENNIKA = {
    "dane_po": {"data": "2026-07-14", "kpir_wpis_id": 1, "rok": 2026, "wartosc": "0"},
    "dane_przed": None,
    "encja": "remanent",
    "encja_id": None,
    "entity_id": NIP_FIRMY,
    "id": 1,
    "operacja": "remanent_poczatkowy",
    "reason": "golden z pola",
    "source": "test",
}


def test_remanent_poczatkowy_2026_0_zl_daje_eksporty_jak_w_polu(
    cfg_pole, baza, tmp_path
) -> None:
    kontekst = Kontekst.nowy(entity_id=NIP_FIRMY, source="test", reason="golden z pola")
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg_pole,
        baza,
        kontekst=kontekst,
        rok=2026,
        data_spisu=date(2026, 7, 14),
        wartosc=Decimal("0"),
        pozycje=[],
    )

    eksport = tmp_path / "dane" / "eksport"
    kpir = (eksport / "kpir-2026.csv").read_bytes()
    assert kpir == (DANE / "kpir-2026.csv").read_bytes()
    # Ten sam wynik słowami: wiersz 1 księgi to sam remanent, bez grosza
    # w żadnej kolumnie kwot.
    wiersze = kpir.decode("utf-8").splitlines()
    assert len(wiersze) == 2
    assert wiersze[1] == (
        "1,2026-07-14,,,,,,Remanent początkowy na dzień 2026-07-14,"
        "0,0,0,0,0,0,0,0,,0,Wartość spisu z natury: 0 zł"
    )
    assert (eksport / "remanenty.csv").read_bytes() == (DANE / "remanenty.csv").read_bytes()

    zapis = json.loads((eksport / "dziennik-zdarzen.jsonl").read_text(encoding="utf-8"))
    zapis.pop("ts")
    # Identyfikator polecenia losowy, więc test sprawdza tylko, że jest, a nie jego wartość.
    assert zapis.pop("command_id")
    assert zapis == _ZAPIS_DZIENNIKA

    # Wzorzec w `dane/` mówi to samo, z własnym znacznikiem czasu.
    zapis_pola = json.loads((DANE / "dziennik-zdarzen.jsonl").read_text(encoding="utf-8"))
    assert zapis_pola.pop("ts") == "2026-08-25T17:12:21.315Z"
    assert zapis_pola.pop("command_id")
    assert zapis_pola == zapis
