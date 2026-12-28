"""P_39 bez deklaracji w programie: wpis człowieka albo odmowa przy odczycie kwoty, nigdy zgadywanie zera.

`zbierz` i `zbierz_kwartal` nie rzucają, gdy P_39 jest nieznane: ewidencja, P_37 i P_38 powstają. Kwoty
zależne od P_39 (P_48, P_51, P_53, P_62) odmawiają tym samym kodem i komunikatem, a generator V7M odmawia
przed plikiem i wierszem w bazie.

Kwoty policzone ręcznie: nadwyżka wpisana 4 500 zł, deklaracja za luty 800 zł, deklaracja za marzec 1 200 zł,
wpis kwartalny 2 500 zł. Ewidencja pusta, więc P_38, P_48 i P_51 to same nadwyżki.
"""

import hashlib
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import transakcja
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import v7m as jpk_v7m
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.jpk import v7k as jpk_v7k
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import kontekst_testowy, oznacz_podmiot


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _deklaracja_v7m(conn, okres, p_62):
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES (?, 'x.xml', '0', '0', '0', '0', '0', ?)",
        (okres, p_62),
    )


_ZALEZNE_OD_P39 = ("p_39", "p_48_podatek_naliczony", "p_51_do_zaplaty", "p_53_nadwyzka_naliczonego", "p_62_do_przeniesienia")


def _odmowa_odczytu(dane, pole):
    with pytest.raises(NieprawidloweDaneError) as blad:
        getattr(dane, pole)
    assert blad.value.kod == "jpk.brak_nadwyzki_otwarcia"
    assert str(blad.value) == dane.p_39_powod


def test_bez_deklaracji_i_bez_wpisu_zbierz_nie_rzuca_a_odczyt_p39_odmawia_z_kodem(conn):
    dane = jpk_dane.zbierz(conn, "2026-04")
    assert dane.p_39_nadwyzka_z_poprzedniej is None
    assert dane.p_39_powod.startswith("W programie nie ma deklaracji za 2026-03")
    assert "jpk nadwyzka-otwarcia --okres 2026-04" in dane.p_39_powod
    for pole in _ZALEZNE_OD_P39:
        _odmowa_odczytu(dane, pole)


def test_p38_i_ewidencja_dostepne_mimo_nieznanej_nadwyzki(conn):
    dane = jpk_dane.zbierz(conn, "2026-04")
    assert dane.sprzedaz == ()
    assert dane.zakup == ()
    assert dane.p_37_suma_podstaw == Decimal("0")
    assert dane.p_38_podatek_nalezny == Decimal("0")
    assert dane.k_10 == Decimal("0")
    assert dane.k_40 == Decimal("0")


def test_wpisana_kwota_trafia_do_p39_i_p48_bez_deklaracji_w_programie(conn):
    jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-04", Decimal("4500"))
    dane = jpk_dane.zbierz(conn, "2026-04")
    assert dane.p_39 == Decimal("4500")
    assert dane.p_48_podatek_naliczony == Decimal("4500")
    assert dane.p_39_powod == ""


def test_wpisane_zero_jest_kwota_i_nie_odmawia(conn):
    jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-04", Decimal("0"))
    dane = jpk_dane.zbierz(conn, "2026-04")
    assert dane.p_39 == Decimal("0")
    assert dane.p_51_do_zaplaty == Decimal("0")


def test_luka_w_ciagu_nie_bierze_starszej_deklaracji_tylko_zostawia_nieznane(conn):
    # Za luty deklaracja w programie (800 zł), za marzec nie wygenerowano. Stary kod dawał 800 zł po cichu.
    _deklaracja_v7m(conn, "2026-02", "800")
    dane = jpk_dane.zbierz(conn, "2026-04")
    assert dane.p_39_nadwyzka_z_poprzedniej is None
    _odmowa_odczytu(dane, "p_39")


def test_wpis_czlowieka_ma_pierwszenstwo_przed_szkicem_gdy_nic_nie_przyjeto(conn):
    # Szkic za marzec (1200 zł) jest tylko wygenerowany, więc nie wyznacza P_39 kwietnia. Wpis człowieka wygrywa.
    _deklaracja_v7m(conn, "2026-03", "1200")
    jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-04", Decimal("9999"))
    assert jpk_dane.zbierz(conn, "2026-04").p_39 == Decimal("9999")


def test_kwartal_bez_deklaracji_za_poprzedni_kwartal_odmawia_a_wpis_daje_kwote(conn):
    dane = jpk_dane.zbierz_kwartal(conn, "2026-06")
    assert dane.kwartal_dane.p_39_nadwyzka_z_poprzedniej is None
    _odmowa_odczytu(dane.kwartal_dane, "p_48_podatek_naliczony")
    jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-06", Decimal("2500"))
    dane = jpk_dane.zbierz_kwartal(conn, "2026-06")
    assert dane.kwartal_dane.p_39 == Decimal("2500")


def test_zly_okres_i_kwota_ujemna_odmawiaja_przed_zapisem(conn):
    with pytest.raises(NieprawidloweDaneError):
        jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-13", Decimal("0"))
    with pytest.raises(NieprawidloweDaneError):
        jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-04", Decimal("-1"))
    assert jpk_dane.nadwyzka_otwarcia(conn, "2026-04") is None


class _CfgStartu:
    """Konfiguracja z datą startu działalności i statusem VAT czynnym (`czynny_w_okresie` czyta je dla dni
    bez profilu). Profil podatkowy, gdy jest, wygrywa z configu."""

    status_vat_do_uzupelnienia = False
    status_vat = "czynny"

    def __init__(self, data_rozpoczecia):
        self._data = data_rozpoczecia

    @property
    def data_rozpoczecia(self):
        if self._data is None:
            raise KonfiguracjaError(
                "config.toml [dzialalnosc] data_rozpoczecia nie jest ustawiona.", kod="konfiguracja.data_rozpoczecia"
            )
        return self._data


def _profil_czynny_od(conn, od, czestotliwosc="miesieczna"):
    with transakcja(conn):
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=od,
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk=czestotliwosc,
            metoda_kasowa=False,
            kod_urzedu_skarbowego="1471",
            nazwa_urzedu="Urząd Skarbowy Testowy",
            adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        )


def test_firma_od_pierwszego_dnia_okresu_ma_p39_zero_bez_wpisu(conn):
    _profil_czynny_od(conn, date(2026, 4, 1))
    dane = jpk_dane.zbierz(conn, "2026-04", cfg=_CfgStartu(date(2026, 4, 1)))
    assert dane.p_39 == Decimal("0")
    assert dane.p_39_powod == ""
    assert jpk_dane.nadwyzka_otwarcia(conn, "2026-04") is None


def test_firma_od_pierwszego_kwartalu_ma_p39_zero_w_deklaracji_kwartalnej(conn):
    _profil_czynny_od(conn, date(2026, 4, 1))
    dane = jpk_dane.zbierz_kwartal(conn, "2026-06", cfg=_CfgStartu(date(2026, 4, 1)))
    assert dane.kwartal_dane.p_39 == Decimal("0")


def test_firma_starsza_bez_deklaracji_nie_zgaduje_a_odczyt_odmawia(conn):
    _profil_czynny_od(conn, date(2026, 1, 1))
    dane = jpk_dane.zbierz(conn, "2026-04", cfg=_CfgStartu(date(2026, 1, 1)))
    assert dane.p_39_nadwyzka_z_poprzedniej is None
    _odmowa_odczytu(dane, "p_39")


def test_nieznana_data_startu_nie_daje_zera(conn):
    _profil_czynny_od(conn, date(2026, 4, 1))
    dane = jpk_dane.zbierz(conn, "2026-04", cfg=_CfgStartu(None))
    assert dane.p_39_nadwyzka_z_poprzedniej is None
    _odmowa_odczytu(dane, "p_39")


def test_generator_v7m_odmawia_bez_p39_i_nie_zostawia_wiersza(conn, tmp_path):
    # Firma starsza niż okres bez deklaracji za poprzedni miesiąc: odmowa przed plikiem i przed wierszem.
    with pytest.raises(NieprawidloweDaneError) as blad:
        jpk_v7m.generuj(conn, _CfgStartu(date(2026, 1, 1)), "2026-04")
    assert blad.value.kod == "jpk.brak_nadwyzki_otwarcia"
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 0
    assert not list(tmp_path.rglob("*.xml"))


# --- P_39 z przyjętego pliku -------------------------------------------------
#
# Plik przyjęty przez urząd jest źródłem P_39 następnego okresu. Szkic w `jpk_v7m_deklaracja` może być nadpisany
# przez ponowne generowanie, więc nie wyznacza P_39, dopóki urząd czegoś nie przyjął.


def _plik_deklaracji(katalog: Path, nazwa: str, p_62: str, *, dodatkowe: str = "") -> tuple[Path, str]:
    """Plik JPK z sekcją deklaracji i jego skrót SHA-256, tak jak zapisuje go wysyłka (skrót idzie do próby).
    `dodatkowe` to surowe elementy P_* dopisane po P_62, np. uzasadnienie korekty (`P_ORDZU`)."""
    bajty = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<JPK xmlns="http://jpk.mf.gov.pl/wzor/2022/02/17/02171/">'
        f"<Deklaracja><PozycjeSzczegolowe><P_62>{p_62}</P_62>{dodatkowe}</PozycjeSzczegolowe></Deklaracja>"
        "</JPK>"
    ).encode("utf-8")
    sciezka = katalog / nazwa
    sciezka.write_bytes(bajty)
    return sciezka, hashlib.sha256(bajty).hexdigest()


def _deklaracja_v7k(conn, okres, p_62):
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml, p_62_do_przeniesienia) "
        "VALUES (?, 1, 'x.xml', ?)",
        (okres, p_62),
    )


def _przyjeta_proba(conn, sciezka, skrot, okres, *, tabela="proba_wysylki_jpk", rozpoczeto="2026-02-10T09:00:00.000Z"):
    """Próba wysyłki na bramkę produkcyjną, którą urząd przyjął (wynik `przetworzone`)."""
    conn.execute(
        f"INSERT INTO {tabela} (okres, srodowisko, tryb_autoryzacji, rozpoczeto_ts, zakonczono_ts, wynik, "
        "skrot_pliku, sciezka_xml_wysylki) VALUES (?, 'prod', 'dane_autoryzujace', ?, ?, 'przetworzone', ?, ?)",
        (okres, rozpoczeto, rozpoczeto, skrot, str(sciezka)),
    )


def _przyjeta_wysylka_v7k(conn, okres, skrot, rozpoczeto="2026-02-10T09:00:00.000Z"):
    """Wysyłka JPK_V7K przyjęta przez urząd, zapisana w rejestrze złożeń tak jak robi to wysyłka produkcyjna
    (`jpk_v7k_wysylka`, status `przetworzone`). Bez tego wiersza `v_zlozenie` nie widzi przyjęcia, a ostrzeżenie
    uznaje kwartał za niezłożony i zwraca pusty tekst."""
    conn.execute(
        "INSERT INTO jpk_v7k_wysylka (okres, tryb_autoryzacji, srodowisko, status, skrot_pliku, wyslano_ts) "
        "VALUES (?, 'dane_autoryzujace', 'prod', 'przetworzone', ?, ?)",
        (okres, skrot, rozpoczeto),
    )


def _konfiguracja(tmp_path, od=date(2026, 1, 1)):
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nip": "1122003017", "nazwa": "Testowa Firma"},
            "sciezki": {"biezace": "biezace"},
            "dzialalnosc": {"data_rozpoczecia": od, "status_vat": "czynny"},
        },
    )


def test_przyjety_plik_daje_p39_nastepnego_okresu_a_nie_nadpisany_szkic(conn, tmp_path):
    # Styczeń wygenerowany i przyjęty (P_62 = 230). Drugi zakup VAT 46 i ponowne generowanie stycznia bez wysyłki
    # nadpisują wiersz deklaracji (276). Luty bierze 230, bo to kwota z pliku przyjętego przez urząd.
    _deklaracja_v7m(conn, "2026-01", "230")
    sciezka, skrot = _plik_deklaracji(tmp_path, "JPK_V7M_2026-01.xml", "230")
    _przyjeta_proba(conn, sciezka, skrot, "2026-01")
    conn.execute("UPDATE jpk_v7m_deklaracja SET p_62_do_przeniesienia = '276' WHERE okres = '2026-01'")
    assert jpk_dane.zbierz(conn, "2026-02").p_39 == Decimal("230")


def test_wpis_za_luty_ma_pierwszenstwo_przed_szkicem_bez_wysylki(conn):
    # Styczeń tylko wygenerowany (P_62 = 230), nic nie przyjęto. Wpis nadwyżki za luty (500) wygrywa ze szkicem.
    _deklaracja_v7m(conn, "2026-01", "230")
    jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2026-02", Decimal("500"))
    assert jpk_dane.zbierz(conn, "2026-02").p_39 == Decimal("500")


def test_ustaw_nadwyzke_odmawia_gdy_poprzedni_okres_przyjety_z_plikiem(conn, tmp_path):
    oznacz_podmiot(conn)
    # Styczeń przyjęty z P_62 = 230. Wpis za luty odmawia przed zapisem i nie zostawia wiersza.
    cfg = _CfgStartu(date(2026, 1, 1))
    _deklaracja_v7m(conn, "2026-01", "230")
    sciezka, skrot = _plik_deklaracji(tmp_path, "JPK_V7M_2026-01.xml", "230")
    _przyjeta_proba(conn, sciezka, skrot, "2026-01")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-02", "500", kontekst=kontekst_testowy())
    assert blad.value.kod == "jpk.nadwyzka_z_pliku"
    assert "230" in str(blad.value)
    assert "2026-01" in str(blad.value)
    assert jpk_dane.nadwyzka_otwarcia(conn, "2026-02") is None


def test_kwartalny_ustaw_odmawia_gdy_v7k_za_poprzedni_kwartal_przyjety(conn, tmp_path):
    oznacz_podmiot(conn)
    # Podatnik kwartalny. V7K za 2027-03 przyjęty z P_62 = 230. Wpis za 2027-06 (500) odmawia i nie zostawia wiersza.
    _profil_czynny_od(conn, date(2026, 1, 1), czestotliwosc="kwartalna")
    cfg = _CfgStartu(date(2026, 1, 1))
    _deklaracja_v7k(conn, "2027-03", "230")
    sciezka, skrot = _plik_deklaracji(tmp_path, "JPK_V7K_2027-03.xml", "230")
    _przyjeta_proba(conn, sciezka, skrot, "2027-03", tabela="proba_wysylki_jpk_v7k")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2027-06", "500", kontekst=kontekst_testowy())
    assert blad.value.kod == "jpk.nadwyzka_z_pliku"
    assert "230" in str(blad.value)
    assert "2027-03" in str(blad.value)
    assert jpk_dane.nadwyzka_otwarcia(conn, "2027-06") is None


def test_pozniejsza_korekta_poza_programem_wylacza_plik_a_wpis_liczy(conn, tmp_path):
    oznacz_podmiot(conn)
    # Styczeń przyjęty z P_62 = 230, potem korekta zarejestrowana poza programem (marzec). Plik przestaje liczyć się
    # w P_39 i w odmowie, więc wpis za luty (500) przechodzi.
    cfg = _CfgStartu(date(2026, 1, 1))
    _deklaracja_v7m(conn, "2026-01", "230")
    sciezka, skrot = _plik_deklaracji(tmp_path, "JPK_V7M_2026-01.xml", "230")
    _przyjeta_proba(conn, sciezka, skrot, "2026-01")
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7M", zlozono="2026-03-01", status="przyjete", zrodlo="recznie", okres="2026-01"
    )
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-02", "500", kontekst=kontekst_testowy())
    assert jpk_dane.zbierz(conn, "2026-02").p_39 == Decimal("500")


def test_przyjety_plik_bez_pliku_nie_siega_po_szkic(conn, tmp_path):
    # Próba przyjęta, ale pliku pod zapisaną ścieżką nie ma (a `cfg` brak, więc nie ma gdzie szukać). Szkic (276) nie
    # wchodzi do P_39, a odczyt kwoty odmawia z nazwą pliku.
    _deklaracja_v7m(conn, "2026-01", "276")
    _przyjeta_proba(conn, tmp_path / "JPK_V7M_2026-01.xml", "a" * 64, "2026-01")
    dane = jpk_dane.zbierz(conn, "2026-02")
    assert dane.p_39_nadwyzka_z_poprzedniej is None
    assert "JPK_V7M_2026-01.xml" in dane.p_39_powod
    _odmowa_odczytu(dane, "p_39")


def test_przyjety_plik_o_innym_skrocie_nie_daje_nadwyzki(conn, tmp_path):
    # Plik przyjęty, ale zmieniony po wysyłce: skrót SHA-256 się nie zgadza, więc P_62 z niego nie wchodzi.
    _deklaracja_v7m(conn, "2026-01", "276")
    sciezka, _ = _plik_deklaracji(tmp_path, "JPK_V7M_2026-01.xml", "230")
    _przyjeta_proba(conn, sciezka, "0" * 64, "2026-01")
    dane = jpk_dane.zbierz(conn, "2026-02")
    assert dane.p_39_nadwyzka_z_poprzedniej is None
    _odmowa_odczytu(dane, "p_39")


def test_przeniesiony_plik_przyjety_szukany_w_biezacych_po_skrocie(conn, tmp_path):
    # Zapisana ścieżka z innego komputera (z backslashami) nie istnieje, ale plik o tej samej nazwie leży w
    # 20_BIEZACE/2026/jpk z tym samym skrótem: P_62 z niego wchodzi do P_39.
    cfg = _konfiguracja(tmp_path)
    katalog = cfg.sciezka("biezace") / "2026" / "jpk"
    katalog.mkdir(parents=True)
    _, skrot = _plik_deklaracji(katalog, "JPK_V7M_2026-01.xml", "230")
    _deklaracja_v7m(conn, "2026-01", "276")
    _przyjeta_proba(conn, r"C:\dane\20_BIEZACE\2026\jpk\JPK_V7M_2026-01.xml", skrot, "2026-01")
    assert jpk_dane.zbierz(conn, "2026-02", cfg=cfg).p_39 == Decimal("230")


def _deklaracja_v7k_pelna(conn, okres, p_62):
    """Wiersz deklaracji kwartalnej za `okres` z kompletą kwotą (przeliczenie porównuje wszystkie pola)."""
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES (?, 1, 'x.xml', '0', '0', '0', '0', '0', ?)",
        (okres, p_62),
    )


def test_korekta_z_uzasadnieniem_przyjeta_daje_p39_nastepnego_okresu(conn, tmp_path):
    # Korekta stycznia z P_ORDZU (tekst uzasadnienia) przyjęta przez urząd. P_ORDZU to tekst, nie kwota: P_39 lutego
    # to P_62 z tego pliku, a nie odmowa.
    _deklaracja_v7m(conn, "2026-01", "230")
    sciezka, skrot = _plik_deklaracji(
        tmp_path, "JPK_V7M_2026-01.xml", "230", dodatkowe="<P_ORDZU>Błąd w fakturze nr 12</P_ORDZU>"
    )
    _przyjeta_proba(conn, sciezka, skrot, "2026-01")
    assert jpk_dane.zbierz(conn, "2026-02").p_39 == Decimal("230")


def test_korekta_kwartalna_z_uzasadnieniem_przyjeta_daje_p39_nastepnego_kwartalu(conn, tmp_path):
    oznacz_podmiot(conn)
    _profil_czynny_od(conn, date(2026, 1, 1), czestotliwosc="kwartalna")
    sciezka, skrot = _plik_deklaracji(
        tmp_path, "JPK_V7K_2026-03.xml", "230", dodatkowe="<P_ORDZU>Błąd w fakturze nr 12</P_ORDZU>"
    )
    _deklaracja_v7k(conn, "2026-03", "230")
    _przyjeta_proba(conn, sciezka, skrot, "2026-03", tabela="proba_wysylki_jpk_v7k")
    dane = jpk_dane.zbierz_kwartal(conn, "2026-06", cfg=_CfgStartu(date(2026, 1, 1)))
    assert dane.kwartal_dane.p_39 == Decimal("230")


def test_inne_nieczytelne_pole_p_nadal_odmawia_przy_przyjetym_pliku(conn, tmp_path):
    # Tylko P_ORDZU i P_61 są tekstem. Każde inne pole P_*, które nie jest kwotą, nadal czyni plik nieczytelnym.
    _deklaracja_v7m(conn, "2026-01", "230")
    sciezka, skrot = _plik_deklaracji(tmp_path, "JPK_V7M_2026-01.xml", "230", dodatkowe="<P_40>abc</P_40>")
    _przyjeta_proba(conn, sciezka, skrot, "2026-01")
    dane = jpk_dane.zbierz(conn, "2026-02")
    assert dane.p_39_nadwyzka_z_poprzedniej is None
    assert "nie daje się odczytać" in dane.p_39_powod
    _odmowa_odczytu(dane, "p_39")


def test_zly_okres_odmawia_kodem_przed_liczeniem_poprzedniego(conn):
    oznacz_podmiot(conn)
    cfg = _CfgStartu(date(2026, 1, 1))
    for zly in ("2026-13", "styczen"):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, zly, "0", kontekst=kontekst_testowy())
        assert blad.value.kod == "jpk.nadwyzka_zly_okres"
    assert conn.execute("SELECT COUNT(*) FROM jpk_nadwyzka_otwarcia").fetchone()[0] == 0


def test_korekta_tego_samego_dnia_co_wysylka_wylacza_plik(conn, tmp_path):
    # Przyjęcie 10 lutego o 9:00, korekta spoza programu tego samego dnia (data bez godziny). Korekta jest późniejsza,
    # więc plik nie liczy się i wpis za luty (500) przechodzi.
    oznacz_podmiot(conn)
    cfg = _CfgStartu(date(2026, 1, 1))
    _deklaracja_v7m(conn, "2026-01", "230")
    sciezka, skrot = _plik_deklaracji(tmp_path, "JPK_V7M_2026-01.xml", "230")
    _przyjeta_proba(conn, sciezka, skrot, "2026-01", rozpoczeto="2026-02-10T09:00:00.000Z")
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7M", zlozono="2026-02-10", status="przyjete", zrodlo="recznie", okres="2026-01"
    )
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-02", "500", kontekst=kontekst_testowy())
    assert jpk_dane.zbierz(conn, "2026-02").p_39 == Decimal("500")


def test_korekta_spoza_programu_bez_wpisu_daje_odmowe_a_nie_szkic(conn, tmp_path):
    # Styczeń przyjęty z P_62 = 230, potem korekta spoza programu. Bez wpisu P_39 lutego nie bierze szkicu (276):
    # to odmowa z powodem.
    oznacz_podmiot(conn)
    _deklaracja_v7m(conn, "2026-01", "276")
    sciezka, skrot = _plik_deklaracji(tmp_path, "JPK_V7M_2026-01.xml", "230")
    _przyjeta_proba(conn, sciezka, skrot, "2026-01")
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7M", zlozono="2026-03-01", status="przyjete", zrodlo="recznie", okres="2026-01"
    )
    dane = jpk_dane.zbierz(conn, "2026-02")
    assert dane.p_39_nadwyzka_z_poprzedniej is None
    assert "korektę" in dane.p_39_powod
    _odmowa_odczytu(dane, "p_39")


def test_v7m_przyjety_przy_przejsciu_na_kwartaly_daje_p39_v7k(conn, tmp_path):
    # Za marzec 2027 (ostatni miesiąc kwartału poprzedniego) plik miesięczny V7M przyjęty przez urząd. Pierwsze
    # kwartalne V7K (czerwiec 2027) bierze z niego P_62.
    oznacz_podmiot(conn)
    _profil_czynny_od(conn, date(2026, 1, 1), czestotliwosc="kwartalna")
    _deklaracja_v7m(conn, "2027-03", "230")
    sciezka, skrot = _plik_deklaracji(tmp_path, "JPK_V7M_2027-03.xml", "230")
    _przyjeta_proba(conn, sciezka, skrot, "2027-03")
    dane = jpk_dane.zbierz_kwartal(conn, "2027-06", cfg=_CfgStartu(date(2026, 1, 1)))
    assert dane.kwartal_dane.p_39 == Decimal("230")


def test_ostrzezenie_po_deklaracji_czyta_przeniesiony_plik_poprzedniego_kwartalu(conn, tmp_path):
    # Deklaracja za czerwiec 2027 złożona, a przyjęty plik za marzec 2027 leży w 20_BIEZACE/2027/jpk, bo zapisana
    # ścieżka pochodzi z innego komputera. Ostrzeżenie czyta P_39 z tego pliku, nie wyjątek.
    oznacz_podmiot(conn)
    _profil_czynny_od(conn, date(2026, 1, 1), czestotliwosc="kwartalna")
    cfg = _konfiguracja(tmp_path)
    katalog = cfg.sciezka("biezace") / "2027" / "jpk"
    katalog.mkdir(parents=True)
    _, skrot = _plik_deklaracji(katalog, "JPK_V7K_2027-03.xml", "230")
    _deklaracja_v7k(conn, "2027-03", "230")
    _przyjeta_proba(
        conn, r"C:\dane\20_BIEZACE\2027\jpk\JPK_V7K_2027-03.xml", skrot, "2027-03", tabela="proba_wysylki_jpk_v7k"
    )
    _deklaracja_v7k_pelna(conn, "2027-06", "999")
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7K", zlozono="2027-07-25", status="przyjete", zrodlo="recznie", okres="2027-06"
    )
    dane = jpk_dane.zbierz_kwartal(conn, "2027-04", cfg=cfg)
    tekst = jpk_v7k.ostrzezenie_zmiany_po_deklaracji(conn, "2027-04", dane, None, cfg)
    assert tekst.startswith("UWAGA: deklaracja kwartalna za 2027-06")


def test_ostrzezenie_po_deklaracji_bez_pliku_daje_powod_zamiast_wyjatku(conn, tmp_path):
    oznacz_podmiot(conn)
    _profil_czynny_od(conn, date(2026, 1, 1), czestotliwosc="kwartalna")
    cfg = _konfiguracja(tmp_path)
    _deklaracja_v7k(conn, "2027-03", "230")
    _przyjeta_proba(
        conn, r"C:\dane\20_BIEZACE\2027\jpk\JPK_V7K_2027-03.xml", "a" * 64, "2027-03", tabela="proba_wysylki_jpk_v7k"
    )
    _deklaracja_v7k_pelna(conn, "2027-06", "999")
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7K", zlozono="2027-07-25", status="przyjete", zrodlo="recznie", okres="2027-06"
    )
    dane = jpk_dane.zbierz_kwartal(conn, "2027-04", cfg=cfg)
    tekst = jpk_v7k.ostrzezenie_zmiany_po_deklaracji(conn, "2027-04", dane, None, cfg)
    assert "JPK_V7K_2027-03.xml" in tekst


_ATRYBUTY_KWOT_DEKLARACJI = {
    "P_37": "p_37_suma_podstaw",
    "P_38": "p_38_podatek_nalezny",
    "P_48": "p_48_podatek_naliczony",
    "P_51": "p_51_do_zaplaty",
    "P_53": "p_53_nadwyzka_naliczonego",
    "P_62": "p_62_do_przeniesienia",
}


def _plik_v7k_z_kwotami(katalog: Path, nazwa: str, kwoty: dict[str, str]) -> tuple[Path, str]:
    """Plik V7K z sześcioma kwotami deklaracji i jego skrót SHA-256, tak jak zapisuje go wysyłka."""
    pola = "".join(f"<{pole}>{wartosc}</{pole}>" for pole, wartosc in kwoty.items())
    bajty = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<JPK xmlns="http://jpk.mf.gov.pl/wzor/2022/02/17/02171/">'
        f"<Deklaracja><PozycjeSzczegolowe>{pola}</PozycjeSzczegolowe></Deklaracja></JPK>"
    ).encode("utf-8")
    sciezka = katalog / nazwa
    sciezka.write_bytes(bajty)
    return sciezka, hashlib.sha256(bajty).hexdigest()


def _wiersz_v7k_z_kwotami(conn, okres: str, kwoty: dict[str, str]) -> None:
    """Wiersz deklaracji kwartalnej z kwotami, tak jak zostawia go generacja szkicu."""
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES (?, 1, 'x.xml', ?, ?, ?, ?, ?, ?)",
        (okres, *(kwoty[pole] for pole in _ATRYBUTY_KWOT_DEKLARACJI)),
    )


def _przyjety_kwartal_2027_06(conn, tmp_path, *, przesuniecie_p62: int) -> Konfiguracja:
    """Q1 2027 przyjęty z P_62 = 230 (daje P_39 za Q2). Q2 przyjęty z kwotami przeliczenia, tylko P_62 przesunięte.
    Wiersz Q2 niesie już przeliczenie, jak szkic po ponownej generacji."""
    oznacz_podmiot(conn)
    _profil_czynny_od(conn, date(2026, 1, 1), czestotliwosc="kwartalna")
    cfg = _konfiguracja(tmp_path)
    katalog = cfg.sciezka("biezace") / "2027" / "jpk"
    katalog.mkdir(parents=True)
    _, skrot_q1 = _plik_deklaracji(katalog, "JPK_V7K_2027-03.xml", "230")
    _deklaracja_v7k(conn, "2027-03", "230")
    _przyjeta_proba(
        conn, r"C:\dane\20_BIEZACE\2027\jpk\JPK_V7K_2027-03.xml", skrot_q1, "2027-03", tabela="proba_wysylki_jpk_v7k"
    )
    _przyjeta_wysylka_v7k(conn, "2027-03", skrot_q1)
    przeliczona = jpk_dane.zbierz_kwartal(conn, "2027-06", cfg=cfg).kwartal_dane
    kwoty = {pole: str(getattr(przeliczona, atrybut)) for pole, atrybut in _ATRYBUTY_KWOT_DEKLARACJI.items()}
    kwoty_pliku = {**kwoty, "P_62": str(przeliczona.p_62_do_przeniesienia + przesuniecie_p62)}
    _, skrot_q2 = _plik_v7k_z_kwotami(katalog, "JPK_V7K_2027-06.xml", kwoty_pliku)
    _wiersz_v7k_z_kwotami(conn, "2027-06", kwoty)
    _przyjeta_proba(
        conn, r"C:\dane\20_BIEZACE\2027\jpk\JPK_V7K_2027-06.xml", skrot_q2, "2027-06", tabela="proba_wysylki_jpk_v7k"
    )
    _przyjeta_wysylka_v7k(conn, "2027-06", skrot_q2)
    return cfg


def test_ostrzezenie_porownuje_z_przyjetym_plikiem_a_nie_z_nadpisanym_wierszem(conn, tmp_path):
    """Szkic kwartału po przyjętej wysyłce nadpisuje wiersz deklaracji. Porównanie idzie z przyjętym plikiem,
    więc różnica między plikiem a nowym przeliczeniem nadal daje ostrzeżenie.
    Ręcznie: plik za 2027-06 ma P_62 o 1 zł wyższe niż przeliczenie, wiersz ma przeliczenie.
    Oczekiwane: UWAGA o zmianie po złożonej deklaracji. Na kodzie sprzed poprawki porównanie idzie z wierszem,
    który zgadza się z przeliczeniem, więc ostrzeżenia nie ma i asercja pada."""
    cfg = _przyjety_kwartal_2027_06(conn, tmp_path, przesuniecie_p62=1)
    dane = jpk_dane.zbierz_kwartal(conn, "2027-04", cfg=cfg)
    tekst = jpk_v7k.ostrzezenie_zmiany_po_deklaracji(conn, "2027-04", dane, None, cfg)
    assert tekst.startswith("UWAGA: deklaracja kwartalna za 2027-06 została już złożona z innymi kwotami")


def test_ostrzezenie_przy_zlozeniu_spoza_programu_po_wysylce_nie_porownuje(conn, tmp_path):
    """Złożenie spoza programu, późniejsze niż przyjęta wysyłka, przejmuje kwoty pliku, więc porównania nie ma.
    Ręcznie: plik i wiersz zgadzają się co do kwot, ale 2027-07-25 złożono poza programem po wysyłce 2026-02-10.
    Oczekiwane: ostrzeżenie, że nie da się porównać, a nie ostrzeżenie o zmianie kwot.
    Na kodzie sprzed poprawki porównanie idzie z wierszem, zgodnym z przeliczeniem, więc nie ma żadnego
    ostrzeżenia i asercja pada."""
    cfg = _przyjety_kwartal_2027_06(conn, tmp_path, przesuniecie_p62=0)
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7K", zlozono="2027-07-25", status="przyjete", zrodlo="recznie", okres="2027-06"
    )
    dane = jpk_dane.zbierz_kwartal(conn, "2027-04", cfg=cfg)
    tekst = jpk_v7k.ostrzezenie_zmiany_po_deklaracji(conn, "2027-04", dane, None, cfg)
    assert tekst.startswith("UWAGA: deklaracji kwartalnej za 2027-06 nie da się porównać")
    assert "została już złożona" not in tekst


def test_przyjety_kwartal_bez_nadwyzki_otwarcia_daje_powod_zamiast_wyjatku(conn, tmp_path):
    """Działalność trwa od 1.01.2026 (config), więc grudzień 2026 to czynne dni, za które w programie nie ma deklaracji
    ani wpisu nadwyżki: P_39 za 2027-03 jest nieznane. Q1 2027 przyjęty z P_62 = 230 i złożony w marcu.
    Oczekiwane: ostrzeżenie dla stycznia 2027 zaczyna się od zdania o przeliczeniu z powodem, bez wyjątku.
    Przy fixturze bez wiersza wysyłki kwartał wygląda na niezłożony i wynik jest pusty; ta asercja to wtedy wykryje."""
    oznacz_podmiot(conn)
    _profil_czynny_od(conn, date(2027, 1, 1), czestotliwosc="kwartalna")
    cfg = _konfiguracja(tmp_path)
    katalog = cfg.sciezka("biezace") / "2027" / "jpk"
    katalog.mkdir(parents=True)
    _, skrot = _plik_deklaracji(katalog, "JPK_V7K_2027-03.xml", "230")
    _deklaracja_v7k(conn, "2027-03", "230")
    _przyjeta_proba(
        conn, r"C:\dane\20_BIEZACE\2027\jpk\JPK_V7K_2027-03.xml", skrot, "2027-03", tabela="proba_wysylki_jpk_v7k"
    )
    _przyjeta_wysylka_v7k(conn, "2027-03", skrot)
    dane = jpk_dane.zbierz_kwartal(conn, "2027-01", cfg=cfg)
    tekst = jpk_v7k.ostrzezenie_zmiany_po_deklaracji(conn, "2027-01", dane, None, cfg)
    assert tekst.startswith("UWAGA: deklaracji kwartalnej za 2027-03 nie da się teraz przeliczyć")


def test_dzialalnosc_od_pierwszego_miesiaca_kwartalu_daje_p39_zero_bez_powodu(conn, tmp_path):
    """Działalność od 1.01.2027 (config i profil), Q1 2027 złożony w marcu, nadwyżki otwarcia nie trzeba wpisywać.
    Grudzień 2026 to dni przed startem działalności: `czynny_w_okresie` daje False, więc P_39 za marzec 2027 to zero,
    a nie nieznana kwota.
    Ręcznie: bez sprzedaży i zakupów przeliczony P_62 to 0,00; plik z P_62 = 0 się zgadza, więc ostrzeżenia nie ma.
    Oczekiwane: P_39 = 0,00 bez powodu i pusty tekst. Test czerwony, gdy ta gałąź uzna P_39 za nieznane."""
    oznacz_podmiot(conn)
    _profil_czynny_od(conn, date(2027, 1, 1), czestotliwosc="kwartalna")
    cfg = _konfiguracja(tmp_path, od=date(2027, 1, 1))
    katalog = cfg.sciezka("biezace") / "2027" / "jpk"
    katalog.mkdir(parents=True)
    _, skrot = _plik_deklaracji(katalog, "JPK_V7K_2027-03.xml", "0")
    _deklaracja_v7k(conn, "2027-03", "0")
    _przyjeta_proba(
        conn, r"C:\dane\20_BIEZACE\2027\jpk\JPK_V7K_2027-03.xml", skrot, "2027-03", tabela="proba_wysylki_jpk_v7k"
    )
    _przyjeta_wysylka_v7k(conn, "2027-03", skrot)
    kwartal = jpk_dane.zbierz_kwartal(conn, "2027-03", cfg=cfg).kwartal_dane
    assert kwartal.p_39 == Decimal("0")
    assert kwartal.p_39_powod == ""
    dane = jpk_dane.zbierz_kwartal(conn, "2027-01", cfg=cfg)
    assert jpk_v7k.ostrzezenie_zmiany_po_deklaracji(conn, "2027-01", dane, None, cfg) == ""
