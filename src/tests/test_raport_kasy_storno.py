"""Storno raportu kasy (RO) z zamkniętego miesiąca (migracja 0352, `uslugi.rejestr_vat.storno_raportu_kasy`).

Dane fikcyjne. Raport 1230,00 zł brutto na stawkę 23 % liczy się ręcznie: netto 1230 × 100 / 123 = 1000,00 zł,
VAT 230,00 zł. Storno tego raportu to wiersz z kwotami −1230,00, −1000,00 i −230,00 zł (K_19 −1000,00, K_20 −230,00).

Test sprawdza skutek w bazie: wiersz storna z minusem w miesiącu raportu (korekta za okres błędu), odniesienie do
raportu, ślad w dzienniku z datą storna, odmowy (drugie storno, storno wcześniejsze niż raport, storno storna,
usunięcie raportu mającego storno) i to, że oryginał zostaje w rejestrze.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core import zegar
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.ksiegi import osoba
from eliczydlo.rejestr_vat import raport_kasy
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_START = date(2026, 1, 1)
_KONIEC = date(2026, 12, 31)
_DATA = "2026-12-10"


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. z okresem obrotowym 2026 i planem kont (wzór z `test_raport_kasy_usuwanie`)."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    yield cfg, conn
    conn.close()


def _kontekst() -> Kontekst:
    return kontekst_testowy("storno raportu kasy")


def _zapisz(cfg, conn, **kwargs):
    domyslne = {
        "kontekst": kontekst_testowy("raport kasy"),
        "data_raportu": _DATA,
        "brutto": "1230,00",
        "stawka": "23",
    }
    return uslugi_rejestr_vat.zapisz_raport_kasy(cfg, conn, **(domyslne | kwargs))


@pytest.fixture
def zegar_po_raportach(monkeypatch):
    """Raport z 3.01.2027 r. jest z przyszłości względem zegara maszyny, a test opisuje rok po nim. Zegar programu
    stoi w 2027 r. po tej dacie, żeby odmowa daty z przyszłości nie zmieniała tego, co test sprawdza."""
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2027, 2, 1, 10, 0).astimezone())


def _liczba(conn, sql: str, *parametry: object) -> int:
    return int(conn.execute(sql, parametry).fetchone()[0])


def _zamknij_rok_2026(cfg, conn) -> None:
    """Zamknięcie okresu wymaga polityki rachunkowości obowiązującej od jego początku (jak w
    `test_raport_kasy_usuwanie`); bez niej program odmawia zamknięcia."""
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości"),
        obowiazuje_od=_START,
        uchwala_data=date(2025, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2025 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    okres_id = _liczba(conn, "SELECT id FROM okres_obrotowy ORDER BY id LIMIT 1")
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy("zamknięcie okresu"), okres_id=okres_id)


def test_storno_z_zamknietego_miesiaca_wpisuje_sie_w_miesiacu_raportu_i_zostawia_oryginal(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)
    _zamknij_rok_2026(cfg, conn)

    komunikat = uslugi_rejestr_vat.storno_raportu_kasy(
        cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2027-01-05"
    )

    assert "RO/2027/0001" in komunikat
    assert "okresie 2026-12" in komunikat
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 2
    oryginal = conn.execute(
        "SELECT okres, brutto, netto, podatek, koryguje_dowod FROM rejestr_vat_raport_kasy "
        "WHERE dowod_sprzedazy = 'RO/2026/0001'"
    ).fetchone()
    assert tuple(oryginal) == ("2026-12", "1230.00", "1000.00", "230.00", None)
    storno = conn.execute(
        "SELECT okres, data_raportu, stawka, brutto, netto, podatek, k_19, k_20, koryguje_dowod "
        "FROM rejestr_vat_raport_kasy WHERE dowod_sprzedazy = 'RO/2027/0001'"
    ).fetchone()
    assert storno[:3] == ("2026-12", "2026-12-10", "23")
    assert Decimal(storno[3]) == Decimal("-1230.00")
    assert Decimal(storno[4]) == Decimal("-1000.00")
    assert Decimal(storno[5]) == Decimal("-230.00")
    assert Decimal(storno[6]) == Decimal("-1000.00")
    assert Decimal(storno[7]) == Decimal("-230.00")
    assert storno[8] == "RO/2026/0001"
    dane = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat.raport_kasy.storno'"
    ).fetchone()
    assert dane is not None
    assert json.loads(dane[0])["koryguje"] == "RO/2026/0001"
    assert json.loads(dane[0])["data_storna"] == "2027-01-05"


def test_storno_w_zamknietym_miesiacu_raportu_wymaga_korekty_gdy_jpk_zlozony(spolka) -> None:
    """Korekta ewidencji za zamknięty miesiąc to storno w tym miesiącu (art. 109 ust. 3e ustawy o VAT), a nie
    odmowa. Gdy JPK za ten miesiąc jest złożony, komunikat mówi o korekcie w ciągu 14 dni."""
    cfg, conn = spolka
    _zapisz(cfg, conn)
    _zamknij_rok_2026(cfg, conn)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2026-12', '2027-01-25', 'przyjete', 'recznie')"
    )

    komunikat = uslugi_rejestr_vat.storno_raportu_kasy(
        cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2026-12-20"
    )

    assert komunikat.endswith(
        "Za ten okres JPK jest już złożony, więc trzeba wysłać korektę ewidencji w ciągu 14 dni "
        "(art. 109 ust. 3e ustawy o VAT)."
    )
    # Ręcznie: storno 1230,00 zł brutto na 23 % to K_19 −1000,00 i K_20 −230,00, w okresie 2026-12.
    wiersz = conn.execute(
        "SELECT okres, k_19, k_20 FROM rejestr_vat_raport_kasy WHERE dowod_sprzedazy = 'RO/2026/0002'"
    ).fetchone()
    assert tuple(wiersz) == ("2026-12", "-1000.00", "-230.00")


def test_po_stornie_w_zamknietym_miesiacu_przechodzi_tylko_poprawny_raport_z_tego_dnia(spolka) -> None:
    """Raport z 10.03.2026 wpisany na 1000,00 zł zamiast 100,00 zł. Po zamknięciu marca i stornie poprawny raport
    z tego dnia wchodzi, więc brutto marca to 1000,00 − 1000,00 + 100,00 = 100,00 zł; przy 23 % raport 100,00 zł to
    netto 81,30 zł (100 × 100 / 123) i VAT 18,70 zł. Raport z 11.03 niczego nie zastępuje, więc jest odmawiany."""
    cfg, conn = spolka
    _zapisz(cfg, conn, data_raportu="2026-03-10", brutto="1000,00")
    _zamknij_rok_2026(cfg, conn)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2026-03', '2026-04-25', 'przyjete', 'recznie')"
    )

    komunikat = uslugi_rejestr_vat.storno_raportu_kasy(
        cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2026-12-20"
    )
    wynik = _zapisz(cfg, conn, data_raportu="2026-03-10", brutto="100,00")

    assert "po tym stornie program przyjmie poprawny raport z tego samego dnia" in komunikat
    assert (wynik.netto, wynik.podatek) == (Decimal("81.30"), Decimal("18.70"))
    assert wynik.opis.endswith(
        "Za ten okres JPK jest już złożony, więc trzeba wysłać korektę ewidencji w ciągu 14 dni "
        "(art. 109 ust. 3e ustawy o VAT)."
    )
    marzec = conn.execute("SELECT brutto FROM rejestr_vat_raport_kasy WHERE okres = '2026-03'").fetchall()
    assert sum((Decimal(brutto) for (brutto,) in marzec), Decimal("0")) == Decimal("100.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, data_raportu="2026-03-11", brutto="100,00")

    assert blad.value.kod == "rejestr_vat.raport_kasy_zamkniety"
    assert "`rejestr-vat raport-kasy-storno`" in str(blad.value)
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 3


def test_po_jednym_stornie_zamkniety_miesiac_przyjmuje_jeden_raport_z_tego_dnia(spolka) -> None:
    """Jeden raport z 10.12.2026 stornowany w zamkniętym roku. Pierwszy raport zastępujący przechodzi, drugi z tego
    samego dnia dostaje odmowę: storno zwalnia jedno miejsce, a każdy raport je zajmuje. Kod sprzed poprawki przepuszcza
    oba, bo wystarczy jedno storno z dnia."""
    cfg, conn = spolka
    _zapisz(cfg, conn)
    _zamknij_rok_2026(cfg, conn)
    uslugi_rejestr_vat.storno_raportu_kasy(
        cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2026-12-20"
    )

    _zapisz(cfg, conn, brutto="1000,00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, brutto="500,00")

    assert blad.value.kod == "rejestr_vat.raport_kasy_zamkniety"
    # Drugi raport z dnia, także na inną stawkę, nie wejdzie w programie: idzie do korekty JPK poza programem.
    assert "Jedno storno przyjmuje jeden raport zastępujący z tego dnia" in str(blad.value)
    assert "także na inną stawkę, dopisz w korekcie JPK poza programem" in str(blad.value)
    # Oryginał, storno i pierwszy raport zastępujący, bez drugiego.
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy WHERE data_raportu = ?", _DATA) == 3


def test_druga_kasa_po_zastepstwie_nie_blokuje_kolejnego_zastepstwa(spolka) -> None:
    """Otwarty miesiąc: raport RO/2026/0001 z 10.12.2026, storno (RO/2026/0002), raport zastępujący (RO/2026/0003) i raport
    drugiej kasy z tego dnia (RO/2026/0004, inna kwota). Po zamknięciu roku storno drugiego raportu (RO/2026/0005)
    zostawia jedno miejsce: jeden nowy raport przechodzi, następny dostaje odmowę. Druga kasa nie zjada zastępstwa,
    bo liczy się miejsca zwolnione stornem, a nie same liczby storn i raportów."""
    cfg, conn = spolka
    _zapisz(cfg, conn)
    uslugi_rejestr_vat.storno_raportu_kasy(
        cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2026-12-20"
    )
    _zapisz(cfg, conn, brutto="1000,00")
    _zapisz(cfg, conn, brutto="500,00")
    _zamknij_rok_2026(cfg, conn)
    uslugi_rejestr_vat.storno_raportu_kasy(
        cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0004", data_storna="2026-12-21"
    )

    _zapisz(cfg, conn, brutto="700,00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, brutto="300,00")

    assert blad.value.kod == "rejestr_vat.raport_kasy_zamkniety"
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy WHERE data_raportu = ?", _DATA) == 6


@pytest.mark.usefixtures("zegar_po_raportach")
def test_storno_w_nastepnym_roku_nie_zmniejsza_sprzedazy_konsumentow_nowego_roku(spolka) -> None:
    """Storno z 2027 r. raportu z 2026 r. wpisuje się w okresie 2026-12, więc zmniejsza sprzedaż konsumentów 2026 r.
    (próg kas), a nie 2027 r. Ręcznie: 1230,00 zł brutto (1000,00 zł netto) z 2026-12-10 i 1230,00 zł brutto z 2027-01-03;
    próg liczy się netto (rejestr_vat/README.md, DU/2024/1902 § 3 ust. 3 pkt 2), więc po stornie 2026 r. to 0,00 zł,
    a 2027 r. nadal 1000,00 zł netto."""
    cfg, conn = spolka
    _zapisz(cfg, conn)
    _zapisz(cfg, conn, data_raportu="2027-01-03")

    uslugi_rejestr_vat.storno_raportu_kasy(
        cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2027-01-05"
    )

    assert raport_kasy.sprzedaz_konsumentom(conn, 2026) == Decimal("0")
    assert raport_kasy.sprzedaz_konsumentom(conn, 2027) == Decimal("1000.00")


def test_zapis_raportu_w_zlozonym_okresie_mowi_o_korekcie(spolka) -> None:
    """Nowy RO za okres, dla którego JPK jest już złożony, to zmiana ewidencji po złożeniu: komunikat wskazuje korektę."""
    cfg, conn = spolka
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2026-12', '2027-01-25', 'przyjete', 'recznie')"
    )

    wynik = _zapisz(cfg, conn)

    assert wynik.opis.endswith(
        "Za ten okres JPK jest już złożony, więc trzeba wysłać korektę ewidencji w ciągu 14 dni "
        "(art. 109 ust. 3e ustawy o VAT)."
    )


def test_drugie_storno_tego_samego_raportu_odmawia(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)
    uslugi_rejestr_vat.storno_raportu_kasy(
        cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2026-12-11"
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_rejestr_vat.storno_raportu_kasy(
            cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2026-12-12"
        )

    assert blad.value.kod == "rejestr_vat.raport_kasy"
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 2


def test_storno_wczesniejsze_niz_raport_odmawia(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)

    with pytest.raises(NieprawidloweDaneError):
        uslugi_rejestr_vat.storno_raportu_kasy(
            cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2026-12-01"
        )

    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 1


def test_storno_storna_i_nieistniejacego_numeru_odmawia(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)
    uslugi_rejestr_vat.storno_raportu_kasy(
        cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2026-12-11"
    )

    with pytest.raises(NieprawidloweDaneError):
        uslugi_rejestr_vat.storno_raportu_kasy(
            cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0002", data_storna="2026-12-12"
        )
    with pytest.raises(NieprawidloweDaneError):
        uslugi_rejestr_vat.storno_raportu_kasy(
            cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0099", data_storna="2026-12-12"
        )

    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 2


def test_raport_ze_stornem_nie_da_sie_usunac_dopoki_storno_istnieje(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)
    uslugi_rejestr_vat.storno_raportu_kasy(
        cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2026-12-11"
    )

    with pytest.raises(NieprawidloweDaneError):
        uslugi_rejestr_vat.usun_raport_kasy(cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001")

    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 2
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'usuniecie_raportu_kasy'") == 0


def test_zapis_raportu_zostawia_wpis_w_dzienniku_z_kwotami(spolka) -> None:
    """Zapis RO wpisuje do dziennika numer i kwoty w tej samej transakcji. Ręcznie: 1230,00 zł brutto na 23 %
    to netto 1000,00 zł i VAT 230,00 zł."""
    cfg, conn = spolka
    wynik = _zapisz(cfg, conn)

    wpisy = conn.execute(
        "SELECT encja, encja_id, dane_po FROM dziennik_zdarzen WHERE operacja = 'zapis_raportu_kasy'"
    ).fetchall()
    assert len(wpisy) == 1
    encja, encja_id, po = wpisy[0]
    assert (encja, encja_id) == ("rejestr_vat_raport_kasy", wynik.rejestr_id)
    po = json.loads(po)
    assert po["dowod"] == "RO/2026/0001"
    assert (po["brutto"], po["netto"], po["podatek"]) == ("1230.00", "1000.00", "230.00")
