"""Usunięcie błędnego raportu kasy (RO) przez jedną funkcję: CLI, okno i strona (C017#4).

Dane fikcyjne. Raport 1230,00 zł brutto na stawkę 23 % liczy się ręcznie: netto
1230 × 100 / 123 = 1000,00 zł, VAT 230,00 zł. Test sprawdza skutek w bazie: wiersz raportu,
wpis w dzienniku zdarzeń (ślad z numerem i kwotami), odmowę w zamkniętym miesiącu i to, że
numer usuniętego raportu nie wraca.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.kpir import model as kpir_model
from eliczydlo.ksiegi import osoba
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.podatki import status_vat as podatki_status_vat
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_jpk_v7m import _zapisz_config

_START = date(2026, 1, 1)
_KONIEC = date(2026, 12, 31)
_DATA = "2026-12-10"
_OKRES = "2026-12"


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. z okresem obrotowym 2026 i planem kont (wzór z `test_ksiegi_storno_odpisu`)."""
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
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC
    )
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    yield cfg, conn
    conn.close()


def _kontekst() -> Kontekst:
    return kontekst_testowy("usunięcie raportu kasy")


def _zapisz(cfg, conn, **kwargs):
    domyslne = {
        "kontekst": kontekst_testowy("raport kasy"),
        "data_raportu": _DATA,
        "brutto": "1230,00",
        "stawka": "23",
    }
    return uslugi_rejestr_vat.zapisz_raport_kasy(cfg, conn, **(domyslne | kwargs))


def _liczba(conn, sql: str, *parametry: object) -> int:
    return int(conn.execute(sql, parametry).fetchone()[0])


def test_usuniecie_raportu_zdejmuje_wiersz_i_zostawia_slad_w_dzienniku(spolka) -> None:
    cfg, conn = spolka
    wynik = _zapisz(cfg, conn)
    assert wynik.dowod == "RO/2026/0001"

    usuniety = uslugi_rejestr_vat.usun_raport_kasy(
        cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001"
    )

    assert usuniety == "Usunięto raport RO/2026/0001. Ślad zostaje w dzienniku zdarzeń."
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 0
    dane = conn.execute(
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'usuniecie_raportu_kasy'"
    ).fetchone()
    assert dane is not None
    przed = json.loads(dane[0])
    assert przed["dowod"] == "RO/2026/0001"
    assert przed["okres"] == _OKRES
    assert przed["brutto"] == "1230.00"
    assert Decimal(przed["netto"]) == Decimal("1000.00")
    assert Decimal(przed["podatek"]) == Decimal("230.00")


def test_numer_usunietego_raportu_nie_wraca_do_puli(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)
    _zapisz(cfg, conn, brutto="615,00")
    uslugi_rejestr_vat.usun_raport_kasy(cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0002")

    nastepny = _zapisz(cfg, conn, brutto="999,00")

    assert nastepny.dowod == "RO/2026/0003"


def test_usuniecie_nieistniejacego_numeru_to_odmowa_bez_zmian(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)

    with pytest.raises(NieprawidloweDaneError):
        uslugi_rejestr_vat.usun_raport_kasy(cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0099")

    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 1


def test_usuniecie_raportu_z_zamknietego_miesiaca_odmawia(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)
    # Zamknięcie okresu wymaga polityki rachunkowości obowiązującej od jego początku (uchwalonej
    # przez zgromadzenie); bez niej program odmawia zamknięcia, zanim dojdzie do odmowy usunięcia.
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
    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie okresu"), okres_id=_okres_id(conn)
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_rejestr_vat.usun_raport_kasy(cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001")

    assert blad.value.kod == "rejestr_vat.raport_kasy_zamkniety"
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'usuniecie_raportu_kasy'") == 0


def test_raport_zw_w_dekrecie_spolki_nie_ma_pozycji_vat_z_kwota_zero(spolka) -> None:
    """Zwolniona nie ma VAT należnego, więc dekret nie dostaje pozycji VAT (zapis z kwotą zero jest zabroniony).
    Ręcznie: 1000,00 zł zw, netto i brutto 1000,00 zł. Przy 23 % VAT należny 230,00 zł jest w dekrecie."""
    cfg, conn = spolka
    # RO zw wymaga statusu czynnego albo zwolnionego VAT na dzień raportu (kartoteka statusu spółki).
    podatki_status_vat.ustal_spolki(
        conn, obowiazuje_od=_START, status_vat="czynny", podstawa="VAT-R przyjęty (test)"
    )
    zw = _zapisz(cfg, conn, brutto="1000,00", stawka="zw")
    dwadziescia_trzy = _zapisz(cfg, conn, data_raportu="2026-12-11")

    assert "<konto VAT należnego>" not in zw.ksiegowanie
    assert "<konto przychodu>:Ma:1000" in zw.ksiegowanie
    assert "<konto VAT należnego>:Ma:230" in dwadziescia_trzy.ksiegowanie


def test_wynik_raportu_spolki_idzie_dekretem_a_nie_do_kpir(spolka) -> None:
    # Spółka nie prowadzi KPiR, więc przychód księguje dekret. Netto 1230,00 zł brutto × 100 / 123 = 1000,00 zł.
    cfg, conn = spolka
    wynik = _zapisz(cfg, conn)

    # Dekret bilansuje się: Wn brutto 1230,00 = Ma netto 1000,00 + Ma VAT 230,00.
    assert "zaksięguj go dekretem `ksiegi dekret ksieguj --data-operacji 2026-12-10 --data-ksiegowania 2026-12-10" in wynik.opis
    assert '--opis "Raport kasy RO/2026/0001" --typ-dowodu <typ z listy wg art. 20 ust. 2 UoR>' in wynik.opis
    assert (
        "--pozycja <konto należności>:Wn:1230,00 --pozycja <konto przychodu>:Ma:1000,00 "
        "--pozycja <konto VAT należnego>:Ma:230,00`"
    ) in wynik.opis
    assert "kpir zaksieguj" not in wynik.opis


def _okres_id(conn) -> int:
    return _liczba(conn, "SELECT id FROM okres_obrotowy ORDER BY id LIMIT 1")


def test_druga_kasa_z_ta_sama_kwota_przechodzi_dopiero_po_potwierdzeniu(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn)
    assert blad.value.kod == "rejestr_vat.raport_kasy"
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 1

    wynik = _zapisz(cfg, conn, potwierdz_druga_kase=True)

    assert wynik.dowod == "RO/2026/0002"
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 2


_KOREKTA = (
    "Za ten okres JPK jest już złożony, więc trzeba wysłać korektę ewidencji w ciągu 14 dni"
    " (art. 109 ust. 3e ustawy o VAT)."
)


def _zloz_jpk_v7m(conn, okres: str) -> None:
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', ?, '2027-01-20', 'przyjete', 'recznie')",
        (okres,),
    )
    conn.commit()


def _zamknij_rok(conn) -> None:
    """Zamyka okres 2026 tak jak w teście odmowy usunięcia wyżej: najpierw polityka rachunkowości."""
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości"),
        obowiazuje_od=_START,
        uchwala_data=date(2025, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2025 Zgromadzenia Współników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie okresu"), okres_id=_okres_id(conn)
    )


def test_zapis_raportu_do_zamknietego_miesiaca_odmawia_bez_wiersza(spolka) -> None:
    """Raport z 10.11.2026 w zamkniętym listopadzie: 1230,00 zł brutto na 23 % to netto 1000,00 zł i VAT 230,00 zł.
    Zapis zmieniłby listopadowy JPK_V7M o te kwoty, więc odmowa, zero wierszy i zero wpisu w dzienniku."""
    cfg, conn = spolka
    _zamknij_rok(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, data_raportu="2026-11-10")

    assert blad.value.kod == "rejestr_vat.raport_kasy_zamkniety"
    assert (
        "CO ZROBIĆ: JPK za 2026-11 nie jest złożony. Plik JPK z programu nie obejmie tej sprzedaży, "
        "bo zamknięty miesiąc nie przyjmuje raportu: dopisz ją do tego JPK poza programem, przed złożeniem."
    ) in str(blad.value)
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'zapis_raportu_kasy'") == 0


def test_zapis_do_zamknietego_miesiaca_z_przyjetym_jpk_mowi_o_korekcie(spolka) -> None:
    cfg, conn = spolka
    _zamknij_rok(conn)
    _zloz_jpk_v7m(conn, "2026-11")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, data_raportu="2026-11-10")

    assert blad.value.kod == "rejestr_vat.raport_kasy_zamkniety"
    assert (
        "CO ZROBIĆ: JPK za 2026-11 jest już przyjęty, więc korektę ewidencji trzeba wysłać w ciągu 14 dni "
        "(art. 109 ust. 3e ustawy o VAT). Plik korekty z programu nie obejmie tej sprzedaży"
    ) in str(blad.value)
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 0


def test_zapis_za_miesiac_z_przyjetym_jpk_przypomina_o_korekcie(spolka) -> None:
    cfg, conn = spolka
    _zloz_jpk_v7m(conn, _OKRES)

    wynik = _zapisz(cfg, conn)

    assert wynik.dowod == "RO/2026/0001"
    assert wynik.uwaga == _KOREKTA
    assert wynik.opis.endswith(_KOREKTA)


def test_usuniecie_za_miesiac_z_przyjetym_jpk_przypomina_o_korekcie(spolka) -> None:
    """Usunięcie raportu 1230,00 zł (netto 1000,00 zł, VAT 230,00 zł) z grudnia, za który JPK przyjęto."""
    cfg, conn = spolka
    _zapisz(cfg, conn)
    _zloz_jpk_v7m(conn, _OKRES)

    komunikat = uslugi_rejestr_vat.usun_raport_kasy(
        cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001"
    )

    assert komunikat == f"Usunięto raport RO/2026/0001. Ślad zostaje w dzienniku zdarzeń. {_KOREKTA}"
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 0


@pytest.fixture
def jdg(tmp_path: Path):
    """JDG na KPiR: raport RO zaksięgowany w KPiR trafia do księgi, a storno wskazuje ten wpis."""
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    oznacz_podmiot(conn)
    yield cfg, conn
    conn.close()


def test_storno_raportu_zaksiegowanego_w_kpir_podaje_lp_wpisu_i_polecenie(jdg) -> None:
    cfg, conn = jdg
    wynik = uslugi_rejestr_vat.zapisz_raport_kasy(
        cfg, conn, kontekst=_kontekst(), data_raportu=_DATA, brutto="1230,00", stawka="23"
    )
    assert wynik.dowod == "RO/2026/0001"
    # Przychód netto 1000,00 zł zaksięgowany pod numerem raportu, w miesiącu raportu.
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    kpir_model.zaksieguj_przychod(
        conn, rok=2026, miesiac=_OKRES, data_zdarzenia=date(2026, 12, 10), kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111", nazwa_kontrahenta="Sklep", opis="Sprzedaż z kasy",
        kwota_netto=Decimal("1000.00"), nip_pracodawcow=[], nr_dowodu="RO/2026/0001",
    )
    lp = conn.execute("SELECT lp FROM kpir_wpis WHERE kol4_nr_dowodu = ?", ("RO/2026/0001",)).fetchone()[0]

    komunikat = uslugi_rejestr_vat.storno_raportu_kasy(
        cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2026-12-15"
    )

    assert f"Lp {lp}" in komunikat
    assert "Storno raportu kasy RO/2026/0001" in komunikat
    assert "kpir zaksieguj przychod" in komunikat


def test_reczne_storno_kpir_przed_usunieciem_raportu_mowi_ze_przychod_wycofany(jdg) -> None:
    # Przychód 1000,00 zł wpisany w KPiR, potem storno ręczne -1000,00 zł pod tym samym numerem. Suma miesiąca to zero,
    # więc usunięcie raportu nie może podać drugiego storna.
    cfg, conn = jdg
    uslugi_rejestr_vat.zapisz_raport_kasy(
        cfg, conn, kontekst=_kontekst(), data_raportu=_DATA, brutto="1230,00", stawka="23"
    )
    _przychod_kpir_z_raportu(conn, "RO/2026/0001")
    kpir_model.zaksieguj_przychod(
        conn, rok=2026, miesiac=_OKRES, data_zdarzenia=date(2026, 12, 10), kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111", nazwa_kontrahenta="Sklep", opis="Storno ręczne",
        kwota_netto=Decimal("-1000.00"), nip_pracodawcow=[], nr_dowodu="RO/2026/0001",
    )

    komunikat = uslugi_rejestr_vat.usun_raport_kasy(cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001")

    assert "jest już wycofany" in komunikat
    assert "kpir zaksieguj przychod" not in komunikat


def test_kpir_z_dwoma_wpisami_tego_raportu_daje_jedno_polecenie_na_sume(jdg) -> None:
    cfg, conn = jdg
    uslugi_rejestr_vat.zapisz_raport_kasy(
        cfg, conn, kontekst=_kontekst(), data_raportu=_DATA, brutto="1230,00", stawka="23"
    )
    _przychod_kpir_z_raportu(conn, "RO/2026/0001")
    kpir_model.zaksieguj_przychod(
        conn, rok=2026, miesiac=_OKRES, data_zdarzenia=date(2026, 12, 11), kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111", nazwa_kontrahenta="Sklep", opis="Dopisek z kasy",
        kwota_netto=Decimal("200.00"), nip_pracodawcow=[], nr_dowodu="RO/2026/0001",
    )

    komunikat = uslugi_rejestr_vat.usun_raport_kasy(cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001")

    assert komunikat.count("kpir zaksieguj przychod") == 1
    assert "--kwota=-1200.00" in komunikat


@pytest.mark.parametrize(
    ("korekta", "oczekiwane"),
    [("-400.00", "--kwota 600.00"), ("-1000.00", None)],
)
def test_ryczalt_podaje_reszte_po_korektach_a_zerowa_reszta_jest_pomijana(jdg, korekta, oczekiwane) -> None:
    # Wpis ryczałtu 1000,00 zł na raport RO. Korekta -400,00 zł zostawia 600,00 zł do wycofania; korekta -1000,00 zł
    # zostawia zero i wtedy nie ma czego podawać.
    cfg, conn = jdg
    uslugi_rejestr_vat.zapisz_raport_kasy(
        cfg, conn, kontekst=_kontekst(), data_raportu=_DATA, brutto="1230,00", stawka="23"
    )
    id_wpisu = conn.execute(
        "INSERT INTO ryczalt_przychod (data_wpisu, data_uzyskania, numer_dowodu, kwota, punkt, stawka_procent, "
        "korygowany_id, entity_id, podmiot_powiazany) VALUES ('2026-12-10', '2026-12-10', 'RO/2026/0001', '1000.00', "
        "'1', '12', NULL, '', 0)"
    ).lastrowid
    conn.execute(
        "INSERT INTO ryczalt_przychod (data_wpisu, data_uzyskania, numer_dowodu, kwota, punkt, stawka_procent, "
        "korygowany_id, entity_id, podmiot_powiazany) VALUES ('2026-12-11', '2026-12-11', 'KOR/2026/0001', ?, "
        "'1', '12', ?, '', 0)",
        (korekta, id_wpisu),
    )

    komunikat = uslugi_rejestr_vat.usun_raport_kasy(cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001")

    if oczekiwane is None:
        assert "ryczalt przychod skoryguj" not in komunikat
    else:
        assert f"--id {id_wpisu} {oczekiwane} --data RRRR-MM-DD --dowod RO/2026/0001" in komunikat


def _zaksieguj_dekret_raportu(conn) -> int:
    """Dekret spółki na przychód raportu RO/2026/0001: 1230,00 zł brutto = 1000,00 zł netto + 230,00 zł VAT."""
    return uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("dekret raportu kasy"),
        data_operacji=date(2026, 12, 10),
        data_zaksiegowania=date(2026, 12, 10),
        opis="Raport kasy RO/2026/0001",
        pozycje=[
            PozycjaDekretu("200", "Wn", Decimal("1230.00")),
            PozycjaDekretu("700", "Ma", Decimal("1000.00")),
            PozycjaDekretu("221", "Ma", Decimal("230.00")),
        ],
    )


def test_dekret_spolki_z_raportem_podaje_storno(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)
    dekret = _zaksieguj_dekret_raportu(conn)

    komunikat = uslugi_rejestr_vat.usun_raport_kasy(cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001")

    assert f"dekret {dekret} ma przychód z tego raportu" in komunikat
    assert f"ksiegi dekret storno --dekret {dekret} " in komunikat


def test_dekret_spolki_ze_stornem_nie_jest_wskazywany(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)
    dekret = _zaksieguj_dekret_raportu(conn)
    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno dekretu raportu kasy"),
        dekret_id=dekret,
        data_zaksiegowania=date(2026, 12, 11),
        opis="Storno dekretu raportu kasy",
    )

    komunikat = uslugi_rejestr_vat.usun_raport_kasy(cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001")

    assert "ksiegi dekret storno" not in komunikat


def _przychod_kpir_z_raportu(conn, numer: str) -> None:
    """Przychód netto 1000,00 zł w grudniu 2026 r. zaksięgowany w KPiR pod numerem raportu. Zakłada remanent 2026 r."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    kpir_model.zaksieguj_przychod(
        conn, rok=2026, miesiac=_OKRES, data_zdarzenia=date(2026, 12, 10), kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111", nazwa_kontrahenta="Sklep", opis="Sprzedaż z kasy",
        kwota_netto=Decimal("1000.00"), nip_pracodawcow=[], nr_dowodu=numer,
    )
