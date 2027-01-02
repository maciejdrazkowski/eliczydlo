"""Zarząd spółki z o.o.: dane na pismach przy wkładach i adresie, badanie na żądanie i mandat bez lat obrotowych.

Wartości oczekiwane są przepisane z opisu kroku N10-3-4 i z tekstu KSH (art. 223, art. 202), a nie liczone funkcjami testowanymi.
Zegar testowy to 1.07.2026 w Warszawie.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.dane_firma import PokazFirme
from eliczydlo.moduly.rdzen.dane_zarzad import DaneBadania, DaneMandatu, PokazDanePisma
from eliczydlo.moduly.rdzen.dane_zawiazanie import ZapiszUmoweSpolki, ZapiszZawiazanie
from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import FormaUmowy, RodzajZdarzenia
from eliczydlo.moduly.rdzen.reguly_zarzad import W_BADANIE, W_MANDAT
from eliczydlo.moduly.rdzen.usluga_firma import firma_pokaz, zmien_firme
from eliczydlo.moduly.rdzen.usluga_zarzad import dane_pisma
from eliczydlo.moduly.rdzen.usluga_zawiazanie import zapisz_umowe_spolki, zapisz_zawiazanie
from eliczydlo.przepisy.zbior import ZbiorPrzepisow
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from tests.moduly.rdzen.test_firma import _firma_w_bazie, _kontekst, _zmien_firme, przepisy  # noqa: F401

_CECHY_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.ZWOLNIONY,
)
_UMOWA = date(2026, 1, 10)
_WKLADY = date(2026, 1, 20)
_ZMIANA_ADRESU = date(2026, 3, 10)


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    """Spółka z umową S24, bez wkładów w zawiązaniu; zegar stoi w połowie roku."""
    kontekst = _kontekst(tmp_path, przepisy, cechy=_CECHY_ZOO)
    kontekst = replace(kontekst, zegar=Zegar(staly=datetime(2026, 7, 1, 12, 0, tzinfo=WARSZAWA)))
    _firma_w_bazie(kontekst)
    umowa = zapisz_umowe_spolki(
        kontekst,
        ZapiszUmoweSpolki(_UMOWA, FormaUmowy.S24, Decimal("5000.00"), Decimal("50.00"), Decimal("19.00")),
    )
    zapisz_zawiazanie(
        kontekst,
        ZapiszZawiazanie(
            umowa_id=umowa.id,
            siedziba="Ulica Testowa 1, Testowo",
            przedmiot="Usługi testowe",
            czas_oznaczony=False,
            czas_trwania=None,
            zgloszono=None,
            podpisali_wszyscy=None,
            odmowa_prawomocna=None,
            wklady_wniesione=None,
            oswiadczenie=None,
        ),
    )
    yield kontekst
    kontekst.conn.close()


def _informacja_o_wkladach(k: Kontekst, dzien: date) -> object:
    return dane_pisma(k, PokazDanePisma(dzien=dzien)).obliczenie.ustalenie("informacja_o_wkladach").wartosc


def test_wklady_wpisane_w_zawiazaniu_usuwaja_informacje_z_pisma(k: Kontekst) -> None:
    assert _informacja_o_wkladach(k, date(2026, 2, 1)) is True
    # Wkłady wpisane w zawiązaniu: od dnia, w którym są wniesione, pismo nie mówi o niewniesionych wkładach.
    zapisz_zawiazanie(
        k,
        ZapiszZawiazanie(
            umowa_id=usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.UMOWA_SPOLKI)[-1].id,
            siedziba="Ulica Testowa 1, Testowo",
            przedmiot="Usługi testowe",
            czas_oznaczony=False,
            czas_trwania=None,
            zgloszono=None,
            podpisali_wszyscy=None,
            odmowa_prawomocna=None,
            wklady_wniesione=_WKLADY,
            oswiadczenie=None,
        ),
    )
    assert _informacja_o_wkladach(k, date(2026, 1, 15)) is True
    assert _informacja_o_wkladach(k, date(2026, 2, 1)) is False


def test_zmiana_adresu_zmienia_adres_na_pismie_od_dnia_zmiany(k: Kontekst) -> None:
    zmien_firme(k, replace(_zmien_firme(od=_ZMIANA_ADRESU), adres_miejscowosc="Gdańsk", adres_ulica="Krótka"))
    przed = dane_pisma(k, PokazDanePisma(dzien=date(2026, 3, 9))).obliczenie.ustalenie("adres").wartosc
    po = dane_pisma(k, PokazDanePisma(dzien=_ZMIANA_ADRESU)).obliczenie.ustalenie("adres").wartosc
    assert "Gdańsk" not in str(przed)
    assert "Gdańsk" in str(po)
    assert firma_pokaz(k, PokazFirme(dzien=_ZMIANA_ADRESU)).adres == po


def test_badanie_na_zadanie_prog_to_jedna_dziesiata_kapitalu(przepisy: ZbiorPrzepisow) -> None:
    dzien = date(2026, 6, 30)
    kapital = Decimal("5000.00")
    na_progu = policz(
        W_BADANIE,
        DaneBadania(nominal_zadajacych=Decimal("500.00"), kapital=kapital),
        cechy=_CECHY_ZOO,
        na_dzien=dzien,
        przepisy=przepisy,
    )
    tuz_pod_progiem = policz(
        W_BADANIE,
        DaneBadania(nominal_zadajacych=Decimal("499.99"), kapital=kapital),
        cechy=_CECHY_ZOO,
        na_dzien=dzien,
        przepisy=przepisy,
    )
    assert na_progu.ustalenie("moga_zadac").wartosc is True
    assert tuz_pod_progiem.ustalenie("moga_zadac").wartosc is False


def test_badanie_na_zadanie_odmawia_nominalu_ponad_kapital(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        policz(
            W_BADANIE,
            DaneBadania(nominal_zadajacych=Decimal("5000.01"), kapital=Decimal("5000.00")),
            cechy=_CECHY_ZOO,
            na_dzien=date(2026, 6, 30),
            przepisy=przepisy,
        )
    assert blad.value.kod == "rdzen.nominal_ponad_kapital"


def test_mandat_bez_lat_obrotowych_i_bez_ostatniego_roku_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    dane = DaneMandatu(
        powolano=date(2026, 1, 10),
        kadencja_lat=None,
        lata=(),
        umowa_do=None,
        ostatni_rok_do=None,
        wspolna_od=None,
        koniec=None,
        powod=None,
    )
    with pytest.raises(Odmowa) as blad:
        policz(W_MANDAT, dane, cechy=_CECHY_ZOO, na_dzien=date(2026, 1, 10), przepisy=przepisy)
    assert blad.value.kod == "rdzen.mandat_brak_lat"
