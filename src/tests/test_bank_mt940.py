"""Testy `bank.mt940`.

Wymóg nadrzędny testowany tutaj wprost: nierozpoznana pozycja/linia
kończy parsowanie wyjątkiem z numerem linii i cytatem jej treści, nigdy
cichym pominięciem."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bank import mt940, rachunki
from eliczydlo.bledy import NieprawidloweDaneError
from tests.stare_fikstury import REPO_ROOT

FIXTURE_20 = REPO_ROOT / "src" / "tests" / "fixtures" / "wyciag_syntetyczny_20.sta"

PRZYKLAD_PROSTY = """:20:STMT0001
:25:PL61109010140000071219812874
:60F:C260901PLN10000,00
:61:2609020902C1230,00NTRFFV20261//12345
:86:Zaplata za FV/2026/1 od Kontrahent Sp. z o.o.
:61:2609030903D500,00NTRFCZYNSZ//67890
:86:Czynsz za biuro wrzesien
:62F:C260930PLN10730,00
-
"""


def test_parsuje_fixture_20_pozycji_kryterium_akceptacji_etapu_5():
    tresc = FIXTURE_20.read_bytes()
    pozycje = mt940.parsuj(tresc, "wyciag_syntetyczny_20.sta")
    assert len(pozycje) == 20


def test_parsuje_dwie_pozycje_z_poprawnym_saldem_narastajacym():
    pozycje = mt940.parsuj(PRZYKLAD_PROSTY, "test.sta")
    assert len(pozycje) == 2
    assert pozycje[0].kwota == Decimal("1230.00")
    assert pozycje[0].saldo_po == Decimal("11230.00")
    assert pozycje[1].kwota == Decimal("-500.00")
    assert pozycje[1].saldo_po == Decimal("10730.00")


def test_opis_z_pola_86_dowiazany_do_poprzedzajacej_pozycji_i_znormalizowany():
    pozycje = mt940.parsuj(PRZYKLAD_PROSTY, "test.sta")
    assert pozycje[0].opis == "Zaplata za FV/2026/1 od Kontrahent Sp. z o.o."
    assert pozycje[1].opis == "Czynsz za biuro wrzesien"


def test_rachunek_wlasny_z_pola_25():
    pozycje = mt940.parsuj(PRZYKLAD_PROSTY, "test.sta")
    assert all(p.rachunek_wlasny == "PL61109010140000071219812874" for p in pozycje)


def test_typ_zrodla_ustawiony_na_mt940():
    pozycje = mt940.parsuj(PRZYKLAD_PROSTY, "test.sta")
    assert all(p.typ_zrodla == "mt940" for p in pozycje)


def test_nierozpoznana_pozycja_61_rzuca_wyjatek_z_numerem_linii_i_cytatem():
    zly = PRZYKLAD_PROSTY.replace(
        ":61:2609020902C1230,00NTRFFV20261//12345",
        ":61:TO NIE JEST POPRAWNA POZYCJA",
    )
    with pytest.raises(NieprawidloweDaneError) as exc_info:
        mt940.parsuj(zly, "test.sta")
    assert exc_info.value.kod == "bank.mt940_parsing"
    komunikat = str(exc_info.value)
    assert "linii 4" in komunikat
    assert "TO NIE JEST POPRAWNA POZYCJA" in komunikat


def test_niezgodnosc_salda_zamkniecia_odrzuca_caly_plik():
    """Saldo zamknięcia niezgodne z saldem otwarcia
    powiększonym o sumę pozycji to błąd PLIKU. Parser rzuca wyjątek przed
    zwróceniem jakiegokolwiek wyciągu, więc import nie zapisze żadnego wiersza."""
    zly = PRZYKLAD_PROSTY.replace("C260930PLN10730,00", "C260930PLN99999,00")
    with pytest.raises(NieprawidloweDaneError, match="Saldo zamknięcia") as exc_info:
        mt940.parsuj_wyciagi(zly, "test.sta")
    assert exc_info.value.kod == "bank.mt940_saldo"
    assert "99999" in str(exc_info.value)


def test_storno_rc_obciaza_a_rd_uznaje_rachunek_zgodnie_z_saldem():
    # SWIFT: RC = storno uznania (obciąża), RD = storno obciążenia (uznaje).
    # Saldo zamknięcia 9950 zgadza się tylko z tym znakiem; odwrócony znak
    # odrzuciłby cały plik (bank.mt940_saldo) albo dał złą kwotę pozycji.
    tresc = (
        ":20:STMT0002\n"
        ":25:PL61109010140000071219812874\n"
        ":60F:C260901PLN10000,00\n"
        ":61:2609020902RC100,00NTRFXXX//1\n"
        ":86:Storno uznania\n"
        ":61:2609030903RD50,00NTRFXXX//2\n"
        ":86:Storno obciazenia\n"
        ":62F:C260930PLN9950,00\n"
        "-\n"
    )
    wyciagi = mt940.parsuj_wyciagi(tresc, "test.sta")
    pozycje = wyciagi[0].pozycje
    assert [p.kwota for p in pozycje] == [Decimal("-100.00"), Decimal("50.00")]
    assert [p.saldo_po for p in pozycje] == [Decimal("9900.00"), Decimal("9950.00")]


def test_drugi_wyciag_z_niezgodnym_saldem_odrzuca_caly_plik():
    # Plik z dwoma wyciągami: błąd w drugim to błąd pliku. Pierwszy wyciąg nie
    # może zostać zwrócony osobno, więc import nie zapisze nic.
    zly_drugi = PRZYKLAD_PROSTY.replace("C260930PLN10730,00", "C260930PLN99999,00")
    with pytest.raises(NieprawidloweDaneError, match="Saldo zamknięcia") as exc_info:
        mt940.parsuj_wyciagi(PRZYKLAD_PROSTY + zly_drugi, "test.sta")
    assert exc_info.value.kod == "bank.mt940_saldo"


def test_zgodne_saldo_zamkniecia_przechodzi():
    wyciagi = mt940.parsuj_wyciagi(PRZYKLAD_PROSTY, "test.sta")
    assert wyciagi[0].saldo_zamkniecia == Decimal("10730.00")


def test_wyciag_z_naglowka_20_25_60f_62f():
    wyciagi = mt940.parsuj_wyciagi(PRZYKLAD_PROSTY, "test.sta")
    assert len(wyciagi) == 1
    wyciag = wyciagi[0]
    assert wyciag.numer == "STMT0001"
    assert wyciag.rachunek_wlasny == "PL61109010140000071219812874"
    assert wyciag.saldo_otwarcia == Decimal("10000.00")
    assert wyciag.saldo_zamkniecia == Decimal("10730.00")
    assert wyciag.data_otwarcia == "2026-09-01"
    assert wyciag.data_zamkniecia == "2026-09-30"
    assert len(wyciag.pozycje) == 2
    assert wyciag.zrodlo_pliku == "test.sta"


def test_dwa_wyciagi_w_jednym_pliku_maja_osobne_pozycje_i_salda():
    wyciagi = mt940.parsuj_wyciagi(PRZYKLAD_PROSTY + PRZYKLAD_PROSTY, "test.sta")
    assert len(wyciagi) == 2
    assert all(len(w.pozycje) == 2 for w in wyciagi)
    assert all(w.saldo_otwarcia == Decimal("10000.00") for w in wyciagi)


def test_plik_konczacy_sie_bez_62f_ma_nieznane_saldo_zamkniecia():
    """Brak danych to brak asercji, nie zgadywanie: plik bez :62F: zapisuje
    wyciąg z saldem zamknięcia None — `bank.salda` wtedy nie twierdzi nic
    o zamknięciu i o łańcuchu (patrz `test_rozjazd_ciagu`)."""
    bez_zamkniecia = PRZYKLAD_PROSTY.replace(":62F:C260930PLN10730,00\n", "")
    wyciagi = mt940.parsuj_wyciagi(bez_zamkniecia, "test.sta")
    assert len(wyciagi) == 1
    assert wyciagi[0].saldo_zamkniecia is None
    assert len(wyciagi[0].pozycje) == 2


def test_parsuj_pozycje_zgodne_z_parsuj_wyciagi():
    caly_plik = PRZYKLAD_PROSTY + PRZYKLAD_PROSTY
    pozycje = mt940.parsuj(caly_plik, "test.sta")
    wyciagi = mt940.parsuj_wyciagi(caly_plik, "test.sta")
    assert pozycje == [p for w in wyciagi for p in w.pozycje]


def test_linia_spoza_jakiegokolwiek_pola_rzuca_wyjatek():
    # Linia bez ŻADNEGO poprzedzającego tagu ':NN:' w całym pliku — inaczej
    # niż linia po ':25:' (która jest legalną linią KONTYNUACJI tego pola
    # wg konwencji MT940, patrz test niżej).
    zly = "SAMOTNA LINIA BEZ TAGU\n:25:PL00000000000000000000000000\n"
    with pytest.raises(NieprawidloweDaneError, match="spoza jakiegokolwiek pola"):
        mt940.parsuj(zly, "test.sta")


def test_linia_kontynuacji_pola_bez_nowego_tagu_jest_doklejana():
    # Linia PO tagu, która sama nie zaczyna się od ':NN:', jest
    # kontynuacją treści poprzedniego pola (konwencja MT940) — nie błędem.
    z_kontynuacja = PRZYKLAD_PROSTY.replace(
        ":25:PL61109010140000071219812874",
        ":25:PL61109010140000071219812874\nlinia kontynuacji rachunku",
    )
    pozycje = mt940.parsuj(z_kontynuacja, "test.sta")
    assert len(pozycje) == 2
    # Doklejona linia nie rozrywa pola, a rachunek jest w zapisie z kartoteki.
    assert pozycje[0].rachunek_wlasny == "PL61109010140000071219812874"


def test_nieznany_tag_rzuca_wyjatek_zamiast_cichego_pominiecia():
    zly = PRZYKLAD_PROSTY.replace(":28C:", ":99:") if ":28C:" in PRZYKLAD_PROSTY else PRZYKLAD_PROSTY + ":99:cos\n"
    # PRZYKLAD_PROSTY nie ma :28C:, więc dopisujemy nieznany tag na końcu.
    zly = PRZYKLAD_PROSTY + ":99Z:nieznany wariant pola\n"
    with pytest.raises(NieprawidloweDaneError, match="Nieznany tag") as exc:
        mt940.parsuj(zly, "test.sta")
    assert exc.value.kod == "bank.mt940_parsing"


def test_pole_86_bez_poprzedzajacej_pozycji_61_rzuca_wyjatek():
    zly = ":20:STMT0001\n:25:PL00000000000000000000000000\n:86:opis bez transakcji\n"
    with pytest.raises(NieprawidloweDaneError, match=r":86:"):
        mt940.parsuj(zly, "test.sta")


def test_pozycja_61_przed_naglowkiem_wyciagu_rzuca_wyjatek():
    zly = ":20:STMT0001\n:61:2609020902C1230,00NTRFXXX//1\n"
    with pytest.raises(NieprawidloweDaneError, match="przed polem"):
        mt940.parsuj(zly, "test.sta")


def test_rozne_separatory_linii_crlf():
    tresc_crlf = PRZYKLAD_PROSTY.replace("\n", "\r\n")
    pozycje = mt940.parsuj(tresc_crlf, "test.sta")
    assert len(pozycje) == 2


def test_kodowanie_cp1250_bajtow():
    tresc_z_polskimi_znakami = PRZYKLAD_PROSTY.replace(
        "Czynsz za biuro wrzesien", "Czynsz za biuro wrześnień ąćęłńóśźż"
    )
    zakodowane = tresc_z_polskimi_znakami.encode("cp1250")
    pozycje = mt940.parsuj(zakodowane, "test.sta")
    assert "wrześnień" in pozycje[1].opis


def test_wiele_wyciagow_w_jednym_pliku_rozdzielonych_myslnikiem():
    dwa_wyciagi = PRZYKLAD_PROSTY + PRZYKLAD_PROSTY
    pozycje = mt940.parsuj(dwa_wyciagi, "test.sta")
    assert len(pozycje) == 4


def test_ekstrakcja_iban_kontrahenta_z_opisu():
    z_ibanem = PRZYKLAD_PROSTY.replace(
        "Zaplata za FV/2026/1 od Kontrahent Sp. z o.o.",
        "Zaplata za FV/2026/1, rachunek PL27114020040000300201355387",
    )
    pozycje = mt940.parsuj(z_ibanem, "test.sta")
    # Rachunek z pola :25: (PL61...) to własny i jest wykluczany; kontrahent to inny numer.
    assert pozycje[0].kontrahent_rachunek == "PL27114020040000300201355387"


def test_tag_ns_jest_realnie_ignorowany_nie_wchlaniany_w_poprzednie_pole():
    # `:NS:` jest w `_TAGI_IGNOROWANE`, ale samymi literami (bez cyfr) nie
    # pasuje do ogólnego kształtu tagu SWIFT ("NN[a]") — bez jawnego
    # wyjątku w `_RE_TAG` linia `:NS:...` nigdy nie trafiłaby do rozpoznania
    # tagu i zostałaby po cichu doklejona jako KONTYNUACJA poprzedniego
    # otwartego pola (tu: `:86:`), zanieczyszczając opis transakcji.
    z_ns = PRZYKLAD_PROSTY.replace(
        ":86:Zaplata za FV/2026/1 od Kontrahent Sp. z o.o.\n",
        ":86:Zaplata za FV/2026/1 od Kontrahent Sp. z o.o.\n:NS:dane niestandardowe banku\n",
    )
    pozycje = mt940.parsuj(z_ns, "test.sta")
    assert len(pozycje) == 2
    assert pozycje[0].opis == "Zaplata za FV/2026/1 od Kontrahent Sp. z o.o."
    assert "dane niestandardowe" not in pozycje[0].opis


def test_dekodowanie_niepoprawnych_bajtow_dochodzi_do_bledu_struktury_a_nie_cichej_utraty():
    # UTF-8 i cp1250 odrzucają te bajty (0x81 jest niezdefiniowany w
    # cp1250); ISO-8859-2 jest kodowaniem "totalnym" (każdy bajt ma jakieś
    # odwzorowanie) — więc łańcuch prób dojdzie do niego i zdekoduje się
    # (na gibberish) zamiast rzucić błąd KODOWANIA. To nie jest cichą
    # utratą treści: gibberish nie pasuje do żadnego rozpoznawanego pola
    # MT940, więc parser i tak kończy wyjątkiem strukturalnym — dokładnie
    # tym samym mechanizmem, który łapie każdą inną nierozpoznaną linię.
    with pytest.raises(NieprawidloweDaneError, match="spoza jakiegokolwiek pola"):
        mt940.parsuj(b"\x81\x83\x00\x01", "test.sta")


@pytest.mark.parametrize(
    ("pole", "rachunek"),
    [
        ("/PL61109010140000071219812874", "PL61109010140000071219812874"),
        ("PL61109010140000071219812874/PLN", "PL61109010140000071219812874"),
        ("61 1090 1014 0000 0712 1981 2874", "PL61109010140000071219812874"),
        ("PL61109010140000071219812874\nRACHUNEK FIRMOWY", "PL61109010140000071219812874"),
        ("/DE89370400440532013000", "DE89370400440532013000"),
        ("DE89 3704 0044 0532 0130 00/EUR", "DE89370400440532013000"),
    ],
)
def test_rachunek_wlasny_bez_dopiskow_banku(pole, rachunek):
    assert rachunki.rachunek_z_pola_25(pole) == rachunek


def _wyciag(rachunek_wlasny: str, opis: str = "Zaplata FV/2026/1") -> str:
    """Minimalny wyciąg z jedną pozycją; saldo 10000,00 + 1230,00 = 11230,00."""
    return (
        ":20:STMT0001\n"
        f":25:{rachunek_wlasny}\n"
        ":60F:C260901PLN10000,00\n"
        ":61:2609020902C1230,00NTRFFV20261//12345\n"
        f":86:{opis}\n"
        ":62F:C260902PLN11230,00\n"
        "-\n"
    )


@pytest.mark.parametrize("rachunek", ["ABC123", "PL6110901014000007121981287"])
def test_nierozpoznany_rachunek_wlasny_odmawia_z_numerem_linii(rachunek):
    # Polski numer z PL musi mieć 26 cyfr, obcy IBAN nie może zaczynać się od PL.
    with pytest.raises(NieprawidloweDaneError, match="rachunek własny :25:") as blad:
        mt940.parsuj(_wyciag(rachunek), "test.sta")
    assert blad.value.kod == "bank.mt940_parsing"
    assert "linii 2" in str(blad.value)


_WLASNY = "PL61109010140000071219812874"
_KONTRAHENT = "PL27114020040000300201355387"
_INNY = "PL88109010140000071219812873"


@pytest.mark.parametrize(
    ("opis", "oczekiwany"),
    [
        # Numer przyklejony do podpola `~38` (tekst z banku): dziś działa, zostaje jako zabezpieczenie.
        (f"Zaplata FV/2026/1 ~38{_KONTRAHENT}", _KONTRAHENT),
        # Goły numer bez PL, ze spacjami: dziś przepada.
        ("Zaplata FV/2026/1 27 1140 2004 0000 3002 0135 5387", _KONTRAHENT),
        # Rachunek własny przed kontrahentem jest pomijany.
        (f"Zaplata {_WLASNY} od {_KONTRAHENT}", _KONTRAHENT),
        # Sam rachunek własny (przelew między kontami) nie daje kontrahenta.
        (f"Przelew na {_WLASNY}", None),
        # Dwa różne numery poza własnym: program nie zgaduje.
        (f"Zaplata {_KONTRAHENT} zwrot {_INNY}", None),
    ],
)
def test_rachunek_kontrahenta_z_pola_86(opis, oczekiwany):
    pozycja = mt940.parsuj(_wyciag(_WLASNY, opis), "test.sta")[0]
    assert pozycja.kontrahent_rachunek == oczekiwany


def _wyciag_z_datami(data_waluty: str, data_ksiegowania: str) -> str:
    """Wyciąg z jedną pozycją 1230,00; saldo 10000,00 + 1230,00 = 11230,00. Pozycja jest w linii 4."""
    return (
        ":20:STMT0002\n"
        f":25:{_WLASNY}\n"
        ":60F:C261230PLN10000,00\n"
        f":61:{data_waluty}{data_ksiegowania}C1230,00NTRFFV20261//12345\n"
        ":86:Zaplata FV/2026/2\n"
        ":62F:C270102PLN11230,00\n"
        "-\n"
    )


@pytest.mark.parametrize(
    ("data_waluty", "data_ksiegowania", "oczekiwana"),
    [
        # Waluta 2.01.2027, księgowanie 31.12: księgowanie wypada 31.12.2026, nie 31.12.2027.
        ("270102", "1231", "2026-12-31"),
        # Waluta 31.12.2026, księgowanie 1.01: księgowanie wypada 1.01.2027, nie 1.01.2026.
        ("261231", "0101", "2027-01-01"),
        # Zwykły przypadek w jednym roku nie zmienia się.
        ("260902", "0902", "2026-09-02"),
    ],
)
def test_data_ksiegowania_na_przelomie_roku_ma_wlasciwy_rok(data_waluty, data_ksiegowania, oczekiwana):
    pozycja = mt940.parsuj(_wyciag_z_datami(data_waluty, data_ksiegowania), "test.sta")[0]
    assert pozycja.data_ksiegowania == oczekiwana


@pytest.mark.parametrize(("data_waluty", "data_ksiegowania"), [("260230", "0302"), ("260901", "0230")])
def test_nieistniejaca_data_w_polu_61_odmawia_z_numerem_linii(data_waluty, data_ksiegowania):
    with pytest.raises(NieprawidloweDaneError, match="Nieistniejąca data") as blad:
        mt940.parsuj(_wyciag_z_datami(data_waluty, data_ksiegowania), "test.sta")
    assert blad.value.kod == "bank.mt940_parsing"
    assert "linii 4" in str(blad.value)


def test_waluta_salda_zamkniecia_inna_niz_otwarcia_odmawia_z_numerem_linii():
    tekst = (
        ":20:STMT0003\n"
        f":25:{_WLASNY}\n"
        ":60F:C260901EUR10000,00\n"
        ":61:2609020902C1230,00NTRFFV20261//12345\n"
        ":86:Zaplata FV/2026/3\n"
        ":62F:C260902PLN11230,00\n"
        "-\n"
    )
    with pytest.raises(NieprawidloweDaneError, match="różni się od waluty") as blad:
        mt940.parsuj(tekst, "test.sta")
    assert blad.value.kod == "bank.mt940_saldo"
    assert "linii 6" in str(blad.value)


def test_waluta_salda_trafia_do_wyciagu():
    wyciag = mt940.parsuj_wyciagi(_wyciag(_WLASNY), "test.sta")[0]
    assert wyciag.waluta == "PLN"


def test_linie_86_sklejane_bez_znaku_odtwarzaja_numer_faktury():
    # Bank złamał :86: po "FV/20"; sklejone bez znaku daje "FV/2026/1", a nie "FV/20 26/1".
    pozycja = mt940.parsuj(_wyciag(_WLASNY, "Zaplata FV/20\n26/1"), "test.sta")[0]
    assert pozycja.opis == "Zaplata FV/2026/1"


def test_pole_86_po_62f_to_informacja_o_wyciagu_nie_pozycja():
    # Saldo: 10000,00 + 1230,00 = 11230,00. Końcowe :86: po :62F: nie dowiązuje się do żadnej pozycji.
    tekst = (
        ":20:STMT0001\n"
        f":25:{_WLASNY}\n"
        ":60F:C260901PLN10000,00\n"
        ":61:2609020902C1230,00NTRFFV20261//12345\n"
        ":86:Zaplata FV/2026/1\n"
        ":62F:C260902PLN11230,00\n"
        ":86:Wyciag miesieczny\n"
        "-\n"
    )
    pozycje = mt940.parsuj(tekst, "test.sta")
    assert len(pozycje) == 1
    assert pozycje[0].opis == "Zaplata FV/2026/1"


def test_druga_linia_61_jest_opisem_dodatkowym_a_wzorzec_bierze_pierwsza():
    # :61: z podpolem 9 w drugiej linii. Kwota 1230,00 z pierwszej linii; saldo 10000,00 + 1230,00 = 11230,00.
    tekst = (
        ":20:STMT0001\n"
        f":25:{_WLASNY}\n"
        ":60F:C260901PLN10000,00\n"
        ":61:2609020902C1230,00NTRFFV//1\n"
        "/OCMT/EUR150,50/\n"
        ":86:Zaplata FV/2026/1\n"
        ":62F:C260902PLN11230,00\n"
        "-\n"
    )
    pozycja = mt940.parsuj(tekst, "test.sta")[0]
    assert pozycja.kwota == Decimal("1230.00")
    assert pozycja.nr_referencyjny_banku == "FV"
    assert pozycja.opis == "/OCMT/EUR150,50/ Zaplata FV/2026/1"
