"""Testy `bank.mt940`.

Wymóg nadrzędny testowany tutaj wprost: nierozpoznana pozycja/linia
kończy parsowanie wyjątkiem z numerem linii i cytatem jej treści, nigdy
cichym pominięciem."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bank import mt940
from eliczydlo.bledy import NieprawidloweDaneError
from tests.conftest import REPO_ROOT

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


def test_niezgodnosc_salda_zamkniecia_rzuca_wyjatek():
    zly = PRZYKLAD_PROSTY.replace("C260930PLN10730,00", "C260930PLN99999,00")
    with pytest.raises(NieprawidloweDaneError, match="Saldo zamknięcia"):
        mt940.parsuj(zly, "test.sta")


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
    assert pozycje[0].rachunek_wlasny == "PL61109010140000071219812874\nlinia kontynuacji rachunku"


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
        "Zaplata za FV/2026/1, rachunek PL61109010140000071219812874",
    )
    pozycje = mt940.parsuj(z_ibanem, "test.sta")
    assert pozycje[0].kontrahent_rachunek == "PL61109010140000071219812874"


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
