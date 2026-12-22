"""Progi wielkości jednostki (art. 3 ust. 1 pkt 1a i 1b) i badania (art. 64 ust. 1 pkt 4)
ustawy o rachunkowości, ze sprawozdania i z kartoteki zatrudnienia.

Liczby oczekiwane policzono ręcznie z przepisu: progi z tekstu jednolitego (DU/1994/591,
t.j. DU/2026/522), euro przeliczone kursem 4,3000 i zaokrąglone do 1000 zł (art. 3 ust. 3).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.kursy.nbp import przelicz_euro
from eliczydlo.ksiegi.sprawozdanie import (
    DaneProgow,
    Progi,
    kategoria_jednostki,
    obowiazek_badania,
    pewnie_co_najmniej_mala,
)
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import kontekst_testowy
from tests.test_ksiegi_sprawozdanie_zal5 import cfg_spolki, spolka  # noqa: F401  (fixture)

#: Mikro: 2 000 000 zł aktywa, 4 000 000 zł przychody, 10 etatów.
MIKRO = Progi(Decimal("2000000"), Decimal("4000000"), Decimal("10"))
#: Mała: 33 000 000 zł aktywa, 66 000 000 zł przychody, 50 etatów.
MALA = Progi(Decimal("33000000"), Decimal("66000000"), Decimal("50"))


def _dane(aktywa: str, przychody: str, zatrudnienie: str) -> DaneProgow:
    return DaneProgow(Decimal(aktywa), Decimal(przychody), Decimal(zatrudnienie))


def test_mala_spolka_w_obu_latach_bez_przekroczen_dwoch_progow() -> None:
    # Rok bieżący i poprzedni: aktywa 30 mln zł (≤ 33 mln), przychody 60 mln zł (≤ 66 mln),
    # zatrudnienie 40 (≤ 50). Mikro przekroczona we wszystkich trzech, mała w żadnym.
    dane = _dane("30000000", "60000000", "40")
    assert kategoria_jednostki((dane, dane), mikro=MIKRO, mala=MALA, status_pierwszego=None) == "mala"


def test_prog_rowny_wartosci_to_nie_przekroczenie() -> None:
    # Dokładnie 33 mln zł aktywów, 66 mln zł przychodów, 50 etatów: „nie przekroczyła”.
    dane = _dane("33000000", "66000000", "50")
    assert kategoria_jednostki((dane,), mikro=MIKRO, mala=MALA, status_pierwszego=None) == "mala"


def test_trzy_przekroczenia_to_jednostka_inna() -> None:
    dane = _dane("40000000", "70000000", "60")
    assert kategoria_jednostki((dane,), mikro=MIKRO, mala=MALA, status_pierwszego=None) == "inna"


def test_status_roku_wczesniejszego_rozstrzyga_wynik_mieszany() -> None:
    # Poprzedni rok przekracza dwie wielkości mikro (5 mln zł aktywów, 5 mln zł przychodów), a bieżący mieści się
    # w progach mikro. Utrata statusu wymaga przekroczenia w OBU latach, a nabycie: nieprzekroczenia w obu, więc
    # sam wynik nie mówi, jaki jest status. Podany status roku poprzedniego rozstrzyga: "mikro" go utrzymuje,
    # a "inna" daje małą, bo mała jest nieprzekroczona w obu latach.
    biezacy = _dane("1500000", "3000000", "8")
    poprzedni = _dane("5000000", "5000000", "8")
    assert kategoria_jednostki((poprzedni, biezacy), mikro=MIKRO, mala=MALA, status_pierwszego="mikro") == "mikro"
    assert kategoria_jednostki((poprzedni, biezacy), mikro=MIKRO, mala=MALA, status_pierwszego="inna") == "mala"


def test_obie_lata_ponad_mikro_daja_mala() -> None:
    # Mikro: 3 mln zł aktywów > 2 mln i 5 mln zł przychodów > 4 mln w obu latach, czyli status mikro
    # utracony. Mała: 3 mln < 33 mln, 5 mln < 66 mln, 8 < 50, czyli status mały utrzymany.
    dane = _dane("3000000", "5000000", "8")
    assert kategoria_jednostki((dane, dane), mikro=MIKRO, mala=MALA, status_pierwszego=None) == "mala"


def test_przekroczenie_w_drugim_roku_ciagu_nie_odbiera_mikro() -> None:
    # Pierwszy rok w progach mikro (1,5 mln zł, 3 mln zł, 8 osób), drugi przekracza dwie wielkości mikro
    # (5 mln zł aktywów, 5 mln zł przychodów). Utrata wymaga przekroczenia w dwóch kolejnych latach, więc mikro zostaje.
    pierwszy = _dane("1500000", "3000000", "8")
    drugi = _dane("5000000", "5000000", "8")
    assert kategoria_jednostki((pierwszy, drugi), mikro=MIKRO, mala=MALA, status_pierwszego=None) == "mikro"


def test_jeden_przekroczony_prog_nie_odbiera_statusu_mikro() -> None:
    # Rok poprzedni przekracza tylko aktywa (2,5 mln zł > 2 mln zł): wciąż co najmniej dwa
    # z trzech progów nie są przekroczone, więc mikro się utrzymuje.
    biezacy = _dane("1500000", "3000000", "8")
    poprzedni = _dane("2500000", "3000000", "8")
    assert kategoria_jednostki((poprzedni, biezacy), mikro=MIKRO, mala=MALA, status_pierwszego=None) == "mikro"


def test_dwa_progi_mikro_w_biezacym_roku_nie_odbieraja_mikro_gdy_poprzedni_w_progach() -> None:
    # Rok 2027: aktywa 2,5 mln zł (> 2 mln), przychody 5 mln zł (> 4 mln), 8 etatów (≤ 10): dwa progi mikro.
    # Rok 2026: 1,5 mln zł, 3 mln zł, 8 etatów: w progach. Utrata wymaga dwóch kolejnych lat z dwoma progami,
    # więc mikro zostaje, a mała jest pewna (nieprzekroczona w obu latach).
    biezacy = _dane("2500000", "5000000", "8")
    poprzedni = _dane("1500000", "3000000", "8")
    assert kategoria_jednostki((poprzedni, biezacy), mikro=MIKRO, mala=MALA, status_pierwszego=None) == "mikro"
    assert pewnie_co_najmniej_mala(biezacy, poprzedni, mala=MALA) is True


def test_mala_przekroczona_w_biezacym_roku_nie_jest_pewna() -> None:
    # Rok 2027: aktywa 40 mln zł (> 33 mln) i przychody 70 mln zł (> 66 mln): dwa progi małej w jednym roku.
    # Rok 2026 bez przekroczeń. Mikro: dwa progi w 2027 przy czystym 2026, więc mikro zostaje (utrata wymaga dwóch
    # lat). Mała: przekroczona w 2027, więc pewność małej to `False`, a zal. 5 nie ma pewnej podstawy.
    biezacy = _dane("40000000", "70000000", "10")
    poprzedni = _dane("1000000", "1000000", "8")
    assert kategoria_jednostki((poprzedni, biezacy), mikro=MIKRO, mala=MALA, status_pierwszego=None) == "mikro"
    assert pewnie_co_najmniej_mala(biezacy, poprzedni, mala=MALA) is False


def test_drugi_kolejny_rok_z_dwoma_progami_odbiera_mikro() -> None:
    # Ręcznie: 2026 w progach mikro. 2027: aktywa 2,5 mln zł > 2 mln i przychody 5 mln zł > 4 mln, czyli dwa progi,
    # ale 2026 ich nie przekroczył, więc mikro zostaje. 2028: to samo przekroczenie w drugim kolejnym roku, więc mikro
    # się traci, a mała (33 mln zł, 66 mln zł, 50 etatów) nie jest przekroczona: status "mala".
    rok_2026 = _dane("1500000", "3000000", "8")
    rok_2027 = _dane("2500000", "5000000", "8")
    assert kategoria_jednostki((rok_2026, rok_2027), mikro=MIKRO, mala=MALA, status_pierwszego=None) == "mikro"
    assert kategoria_jednostki(
        (rok_2026, rok_2027, rok_2027), mikro=MIKRO, mala=MALA, status_pierwszego=None
    ) == "mala"


def test_eur_przeliczony_kursem_zaokragla_sie_do_tysiecy_zl() -> None:
    # 3 125 000 euro × 4,3000 = 13 437 500 zł; w zaokrągleniu do 1000 zł (połowa w górę)
    # to 13 438 000 zł. Próg przychodów: 6 250 000 euro × 4,3000 = 26 875 000 zł.
    assert przelicz_euro(Decimal("3125000"), Decimal("4.3")) == Decimal("13438000")
    assert przelicz_euro(Decimal("6250000"), Decimal("4.3")) == Decimal("26875000")


BADANIE = Progi(Decimal("13438000"), Decimal("26875000"), Decimal("50"))


def test_badanie_gdy_w_roku_poprzednim_spelnione_wszystkie_trzy() -> None:
    poprzedni = _dane("13438000", "26875000", "50")
    assert obowiazek_badania(poprzedni, BADANIE) is True


def test_badanie_wymaga_dwoch_z_trzech_nie_jednego() -> None:
    # Spełnione tylko zatrudnienie (50 osób): aktywa 13 437 000 zł są poniżej progu
    # 13 438 000 zł, a przychody 26 000 000 zł poniżej 26 875 000 zł. Jeden z trzech, brak badania.
    poprzedni = _dane("13437000", "26000000", "50")
    assert obowiazek_badania(poprzedni, BADANIE) is False


def test_badanie_bez_roku_poprzedniego_nie_powstaje() -> None:
    assert obowiazek_badania(None, BADANIE) is False


# --- Usługi na księgach (spółka z fixtury: rok 2026 zamknięty, rok 2027 otwarty) ---


def test_progi_jednostki_zapisuja_zatrudnienie_z_oswiadczenia(spolka, tmp_path: Path) -> None:
    conn, okres_2026, _okres_2027 = spolka
    ocena = uslugi_ksiegi.progi_jednostki(cfg_spolki(tmp_path), conn, okres_id=okres_2026)
    assert ocena.kategoria == "mikro"
    assert ocena.zrodlo_zatrudnienia == "oswiadczenie"
    assert ocena.biezacy.zatrudnienie == Decimal("3")
    assert ocena.poprzedni is None
    assert ocena.obowiazek_badania is False


def test_brak_podpisu_to_pozycja_do_zrobienia_a_zapis_ja_zdejmuje(spolka, tmp_path: Path) -> None:
    conn, okres_2026, _okres_2027 = spolka
    kontekst = kontekst_testowy("podpis sprawozdania")
    ocena = uslugi_ksiegi.progi_jednostki(cfg_spolki(tmp_path), conn, okres_id=okres_2026)
    assert any("podpis sprawozdania: brak" in p for p in ocena.pozycje)

    uslugi_ksiegi.zapisz_podpis_i_badanie(
        conn,
        kontekst=kontekst,
        okres_id=okres_2026,
        podpisal="Testowa Osoba",
        data_podpisu=date(2027, 3, 1),
        zarzad_jednoosobowy=True,
    )
    ocena = uslugi_ksiegi.progi_jednostki(cfg_spolki(tmp_path), conn, okres_id=okres_2026)
    assert ocena.pozycje == ()


def test_brak_zatrudnienia_to_odmowa_a_nie_zero(spolka, tmp_path: Path) -> None:
    conn, okres_2026, _okres_2027 = spolka
    conn.execute("DELETE FROM sprawozdanie_zatrudnienie WHERE okres_id = ?", (okres_2026,))
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.progi_jednostki(cfg_spolki(tmp_path), conn, okres_id=okres_2026)
    assert blad.value.kod == "ksiegi.brak_zatrudnienia"


def test_zatrudnienie_ujemne_odmawia_zapisu(spolka) -> None:
    conn, okres_2026, _okres_2027 = spolka
    with pytest.raises(NieprawidloweDaneError):
        uslugi_ksiegi.zapisz_zatrudnienie(
            conn,
            kontekst=kontekst_testowy("zatrudnienie"),
            okres_id=okres_2026,
            zatrudnienie=Decimal("-1"),
            oswiadczyl="Testowy Kierownik",
            dzien=date(2027, 1, 20),
        )


def test_badanie_bez_kursu_to_nie_ustalono_i_pozycja(spolka, tmp_path: Path) -> None:
    conn, _okres_2026, okres_2027 = spolka
    ocena = uslugi_ksiegi.progi_jednostki(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    assert ocena.poprzedni is not None
    assert ocena.obowiazek_badania is None
    assert any("brak kursu NBP" in p for p in ocena.pozycje)


def test_badanie_z_kursem_dla_malej_spolki_nie_powstaje(spolka, tmp_path: Path) -> None:
    conn, _okres_2026, okres_2027 = spolka
    ocena = uslugi_ksiegi.progi_jednostki(cfg_spolki(tmp_path), conn, okres_id=okres_2027, kurs_eur=Decimal("4.3"))
    assert ocena.obowiazek_badania is False
    assert not any("badanie" in p for p in ocena.pozycje)


def test_zalacznik_5_odmowa_gdy_spolka_ponad_progami(spolka, monkeypatch, tmp_path: Path) -> None:
    # Progi mikro i małej ustawione na 1 zł: księgi spółki (5 000 zł aktywów, 3 etaty)
    # przekraczają je tak, że spółka staje się „inna”, a załącznik nr 5 odmawia.
    prawdziwe = rejestr_regul.wartosc

    def prog_jednostkowy(klucz: str, dzien: date) -> Decimal:
        if klucz.startswith(("uor_mikro_", "uor_mala_")):
            return Decimal("1")
        return prawdziwe(klucz, dzien)

    monkeypatch.setattr(rejestr_regul, "wartosc", prog_jednostkowy)
    conn, okres_2026, _okres_2027 = spolka
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2026)
    assert blad.value.kod == "ksiegi.zalacznik_ponad_progi"


def test_zalacznik_5_dla_malej_spolki_daje_sprawozdanie(spolka, tmp_path: Path) -> None:
    conn, okres_2026, _okres_2027 = spolka
    sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2026)
    assert sprawozdanie.zalacznik == "5"


# --- Status roku poprzedniego, gdy księgi nie mają wszystkich lat od początku działalności ---
# Fikcyjna spółka z fixtury zaczyna działalność 1.01.2026. Podmiana początku na 1.03.2025 udaje, że księgi
# nie mają roku, w którym spółka już działała, więc status roku 2026 trzeba podać ręcznie.


def _dzialalnosc_zaczeta_przed_ksiegami(monkeypatch) -> None:
    monkeypatch.setattr(uslugi_ksiegi, "_poczatek_dzialalnosci", lambda cfg, conn: date(2025, 3, 1))


def test_bez_statusu_roku_poprzedniego_status_jest_nieustalony(spolka, monkeypatch, tmp_path: Path) -> None:
    _dzialalnosc_zaczeta_przed_ksiegami(monkeypatch)
    conn, _okres_2026, okres_2027 = spolka
    ocena = uslugi_ksiegi.progi_jednostki(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    assert ocena.kategoria == "nieustalona"
    assert any("status roku poprzedniego" in p for p in ocena.pozycje)


def test_status_roku_poprzedniego_podany_liczy_kategorie_i_zostawia_slad(spolka, monkeypatch, tmp_path: Path) -> None:
    _dzialalnosc_zaczeta_przed_ksiegami(monkeypatch)
    conn, _okres_2026, okres_2027 = spolka
    uslugi_ksiegi.ustaw_status_roku_poprzedniego(
        conn,
        kontekst=kontekst_testowy("status roku poprzedniego"),
        okres_id=okres_2027,
        kategoria="mikro",
        osoba="Anna Testowa",
        dzien=date(2027, 12, 31),
    )
    ocena = uslugi_ksiegi.progi_jednostki(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    assert ocena.kategoria == "mikro"
    # `Row` z połączenia nie równa się krotce: porównujemy wartości wiersza, nie jego typ.
    assert tuple(conn.execute(
        "SELECT kategoria, osoba, dzien FROM status_poprzedniego_roku WHERE okres_id = ?", (okres_2027,)
    ).fetchone()) == ("mikro", "Anna Testowa", "2027-12-31")
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'status_roku_poprzedniego'"
    ).fetchone()[0] == 1


def test_status_roku_poprzedniego_odmawia_bez_kategorii_osoby_i_w_zamknietym_okresie(spolka, monkeypatch) -> None:
    _dzialalnosc_zaczeta_przed_ksiegami(monkeypatch)
    conn, _okres_2026, okres_2027 = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.ustaw_status_roku_poprzedniego(
            conn, kontekst=kontekst_testowy("status"), okres_id=okres_2027,
            kategoria="duza", osoba="Anna Testowa", dzien=date(2027, 12, 31),
        )
    assert blad.value.kod == "ksiegi.status_roku_kategoria"
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.ustaw_status_roku_poprzedniego(
            conn, kontekst=kontekst_testowy("status"), okres_id=okres_2027,
            kategoria="mikro", osoba="  ", dzien=date(2027, 12, 31),
        )
    assert blad.value.kod == "ksiegi.status_roku_osoba"
    conn.execute("UPDATE okres_obrotowy SET status = 'zamkniety' WHERE id = ?", (okres_2027,))
    conn.commit()
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.ustaw_status_roku_poprzedniego(
            conn, kontekst=kontekst_testowy("status"), okres_id=okres_2027,
            kategoria="mikro", osoba="Anna Testowa", dzien=date(2027, 12, 31),
        )
    assert blad.value.kod == "ksiegi.status_roku_zamkniety"
    assert conn.execute("SELECT COUNT(*) FROM status_poprzedniego_roku").fetchone()[0] == 0

