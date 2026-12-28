"""Faktury VAT RR przez CLI i adaptery klientów (reguła 4: CLI, okno i strona idą przez
`klienci/polecenia.py`, każdy klient z testem). Przypadki z zlecenia idą przez `main`."""

from __future__ import annotations

import io
import sys
from datetime import UTC, datetime, date
from decimal import Decimal

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.kpir import model as kpir_model
from eliczydlo.klienci import polecenia as adaptery
from eliczydlo.rejestr_vat import vat_rr as dom
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, zasiej_zbieg_tytulow
from tests.test_jpk_v7m import _zapisz_config

RACHUNEK_ROLNIKA = "10203040506070809010111213"
TYTUL_2027 = "Zapłata faktury VAT RR/2027/0001 z 15.04.2027"


@pytest.fixture(autouse=True)
def _zegar_po_zaplatach_2027(monkeypatch: pytest.MonkeyPatch) -> None:
    """Zapłaty RR z 2027 r. są z przyszłości dla zegara CI (2026 r.), więc zegar programu stoi po nich."""
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 12, 31, 10, 0, tzinfo=UTC))


@pytest.fixture
def sciezka(tmp_path):
    plik = _zapisz_config(tmp_path)
    tekst = plik.read_text(encoding="utf-8")
    tekst = tekst.replace("[dzialalnosc]\n", '[dzialalnosc]\nstatus_vat = "czynny"\n', 1)
    plik.write_text(tekst.replace("[firma]\n", '[firma]\nadres = "ul. Testowa 1, 00-001 Testowo"\n', 1), encoding="utf-8")
    polaczenie = db.polacz(_cfg(plik).sciezka("baza_danych"))
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    oznacz_podmiot(polaczenie)
    for rok in (2026, 2027):
        kpir_model.zapisz_remanent_poczatkowy(polaczenie, rok=rok, data_spisu=date(rok, 1, 4), wartosc=Decimal("0"))
    polaczenie.close()
    return plik


def _kontekst() -> Kontekst:
    return Kontekst.nowy(entity_id=NIP_TESTOWY, source="cli", reason="test: rr klient")


def _cfg(sciezka):
    return core_config.wczytaj(sciezka_config=sciezka)


def _baza(sciezka):
    return db.polacz(_cfg(sciezka).sciezka("baza_danych"))


def _cli(sciezka, *argumenty: str) -> int:
    return main(["--config", str(sciezka), *argumenty])


def _rolnik_cli(sciezka, *, rachunek: str | None = RACHUNEK_ROLNIKA) -> int:
    argumenty = [
        "rr", "rolnik", "dodaj", "--nazwa", "Jan Kowalski", "--adres", "Wieś 1, 00-001 Wieś",
        "--data-oswiadczenia", "2027-01-02", "--wskazany-w-ksef", "nie",
    ]
    if rachunek is not None:
        argumenty += ["--rachunek", rachunek]
    wejscie = sys.stdin
    sys.stdin = io.StringIO("44051401458\n")
    try:
        assert _cli(sciezka, *argumenty) == 0
    finally:
        sys.stdin = wejscie
    baza = _baza(sciezka)
    try:
        return int(baza.execute("SELECT MAX(id) FROM rolnik_ryczaltowy").fetchone()[0])
    finally:
        baza.close()


def _wystaw_cli(sciezka, rolnik_id: int, data: str = "2027-04-15") -> int:
    assert _cli(
        sciezka, "rr", "wystaw", "--rolnik", str(rolnik_id), "--data-nabycia", data,
        "--data-wystawienia", data, "--produkt", "Pszenica konsumpcyjna", "--klasa-jakosc", "klasa I", "--jednostka", "t", "--ilosc", "10",
        "--cena", "1000,00", "--zwiazane-z-dostawa", "tak", "--dostawa-ciagla", "nie",
    ) == 0
    baza = _baza(sciezka)
    try:
        return int(baza.execute("SELECT MAX(id) FROM faktura_rr").fetchone()[0])
    finally:
        baza.close()


def _rejestr(sciezka, numer: str) -> list[tuple]:
    baza = _baza(sciezka)
    try:
        return [
            tuple(w)
            for w in baza.execute(
                "SELECT r.okres, r.dokument_zakupu, r.prawo_do_odliczenia, r.k_42, r.k_43 "
                "FROM rejestr_vat_zakup r JOIN faktura_zakupu f ON f.id = r.faktura_zakupu_id WHERE f.numer_faktury = ?",
                (numer,),
            ).fetchall()
        ]
    finally:
        baza.close()


def test_przypadek_1_cli_zaplata_z_tytulem_daje_odliczenie_700_zl(sciezka, capsys):
    rolnik_id = _rolnik_cli(sciezka)
    faktura_id = _wystaw_cli(sciezka, rolnik_id)
    assert _cli(
        sciezka, "rr", "zaplac", "--id", str(faktura_id), "--data", "2027-04-20",
        "--forma", "przelew", "--rachunek", RACHUNEK_ROLNIKA, "--tytul", TYTUL_2027,
    ) == 0
    wyjscie = capsys.readouterr().out
    assert "RR/2027/0001" in wyjscie
    assert "odliczenie zwrotu w okresie 2027-04" in wyjscie
    assert _rejestr(sciezka, "RR/2027/0001") == [("2027-04", "VAT_RR", "pelne", "10000.00", "700.00")]


def test_przypadek_2_cli_gotowka_zwrot_idzie_w_koszt_kpir(sciezka, capsys):
    rolnik_id = _rolnik_cli(sciezka)
    faktura_id = _wystaw_cli(sciezka, rolnik_id)
    assert _cli(sciezka, "rr", "zaplac", "--id", str(faktura_id), "--data", "2027-04-20", "--forma", "gotowka") == 0
    wyjscie = capsys.readouterr().out
    assert "bez odliczenia zwrotu, zwrot w KPiR" in wyjscie
    assert "Zwrot 700.00 zł wpisany do KPiR" in wyjscie
    assert "art. 116 ust. 6 pkt 2" in wyjscie
    assert _rejestr(sciezka, "RR/2027/0001") == [("2027-04", "VAT_RR", "brak", None, None)]


def test_przypadek_3_cli_zaplata_po_14_dniach_z_tytulem_nadal_daje_odliczenie(sciezka, capsys):
    """Zapłata 20 dni po wystawieniu: ustawa nie wiąże odliczenia z terminem zapłaty, więc
    warunki z ust. 6 decydują, a nie dzień zapłaty."""
    rolnik_id = _rolnik_cli(sciezka)
    faktura_id = _wystaw_cli(sciezka, rolnik_id)
    assert _cli(
        sciezka, "rr", "zaplac", "--id", str(faktura_id), "--data", "2027-05-05",
        "--forma", "przelew", "--rachunek", RACHUNEK_ROLNIKA, "--tytul", TYTUL_2027,
    ) == 0
    assert "odliczenie zwrotu w okresie 2027-05" in capsys.readouterr().out
    assert _rejestr(sciezka, "RR/2027/0001")[0][:3] == ("2027-05", "VAT_RR", "pelne")


def test_cli_zaplata_w_nastepnym_roku_z_tytulem_rejestr_w_styczniu(sciezka, capsys):
    rolnik_id = _rolnik_cli(sciezka)
    faktura_id = _wystaw_cli(sciezka, rolnik_id, data="2026-12-20")
    tytul = dom.tytul_podpowiedz("RR/2026/0001", date(2026, 12, 20))
    assert _cli(
        sciezka, "rr", "zaplac", "--id", str(faktura_id), "--data", "2027-01-08",
        "--forma", "przelew", "--rachunek", RACHUNEK_ROLNIKA, "--tytul", tytul,
    ) == 0
    assert "odliczenie zwrotu w okresie 2027-01" in capsys.readouterr().out
    assert _rejestr(sciezka, "RR/2026/0001") == [("2027-01", "VAT_RR", "pelne", "10000.00", "700.00")]


def test_cli_wystawienie_po_7_dniu_zwraca_blad(sciezka, capsys):
    rolnik_id = _rolnik_cli(sciezka)
    assert _cli(
        sciezka, "rr", "wystaw", "--rolnik", str(rolnik_id), "--data-nabycia", "2027-04-15",
        "--data-wystawienia", "2027-04-23", "--produkt", "Pszenica", "--klasa-jakosc", "klasa I", "--jednostka", "t",
        "--ilosc", "10", "--cena", "1000,00", "--zwiazane-z-dostawa", "tak", "--dostawa-ciagla", "nie",
    ) == 1
    assert "7. dnia" in capsys.readouterr().out


def test_cli_wystawienie_podaje_koszt_netto_w_kpir(sciezka, capsys):
    rolnik_id = _rolnik_cli(sciezka)
    _wystaw_cli(sciezka, rolnik_id)
    wyjscie = capsys.readouterr().out
    assert "Koszt netto 10000.00 zł wpisany do KPiR (dzień wystawienia)" in wyjscie


def test_cli_lista_pokazuja_fakture_i_podpowiedz_tytulu(sciezka, capsys):
    rolnik_id = _rolnik_cli(sciezka)
    faktura_id = _wystaw_cli(sciezka, rolnik_id)
    assert _cli(sciezka, "rr", "lista", "--rok", "2027") == 0
    wyjscie = capsys.readouterr().out
    assert str(faktura_id) in wyjscie
    assert "RR/2027/0001" in wyjscie
    assert "niezapłacona" in wyjscie
    assert f"tytuł przelewu: {TYTUL_2027}" in wyjscie


def test_cli_nabycie_niezwiazane_z_dostawa_daje_brak_i_zwrot_w_kpir(sciezka):
    # R176#1, art. 116 ust. 6 pkt 1: flaga `--zwiazane-z-dostawa nie` dochodzi do usługi. Zapłata z poprawnym tytułem
    # daje prawo „brak”, K_42 i K_43 puste, a zwrot 700,00 zł (10 000 zł x 7 %) idzie w koszt KPiR kwietnia 2027.
    rolnik_id = _rolnik_cli(sciezka)
    assert _cli(
        sciezka, "rr", "wystaw", "--rolnik", str(rolnik_id), "--data-nabycia", "2027-04-15",
        "--data-wystawienia", "2027-04-15", "--produkt", "Pszenica konsumpcyjna", "--klasa-jakosc", "klasa I",
        "--jednostka", "t", "--ilosc", "10", "--cena", "1000,00", "--zwiazane-z-dostawa", "nie", "--dostawa-ciagla", "nie",
    ) == 0
    baza = _baza(sciezka)
    try:
        faktura_id = int(baza.execute("SELECT MAX(id) FROM faktura_rr").fetchone()[0])
    finally:
        baza.close()
    assert _cli(
        sciezka, "rr", "zaplac", "--id", str(faktura_id), "--data", "2027-04-20",
        "--forma", "przelew", "--rachunek", RACHUNEK_ROLNIKA, "--tytul", TYTUL_2027,
    ) == 0
    assert _rejestr(sciezka, "RR/2027/0001") == [("2027-04", "VAT_RR", "brak", None, None)]
    baza = _baza(sciezka)
    try:
        zwrot = [tuple(w) for w in baza.execute(
            "SELECT kol12_zakup_towarow FROM kpir_wpis WHERE kol8_opis LIKE 'Zwrot zryczałtowany%'"
        ).fetchall()]
    finally:
        baza.close()
    assert zwrot == [("700.00",)]


def test_adapter_zaplaty_jest_ta_sama_usluga_co_cli(sciezka):
    """Okno i strona wołają adaptery z `(cfg, conn, kontekst=...)`, tak jak CLI: wynik adaptera
    to wynik usługi, bez osobnej logiki."""
    cfg = _cfg(sciezka)
    baza = _baza_otwarta(sciezka)
    try:
        rolnik_id = adaptery.dodaj_rolnika_rr(
            cfg,
            baza,
            nazwa="Jan Kowalski",
            adres="Wieś 1, 00-001 Wieś",
            pesel="44051401458",
            nip=None,
            rachunek=RACHUNEK_ROLNIKA,
            data_oswiadczenia=date(2027, 1, 2),
            wskazany_w_ksef=False,
            kontekst=_kontekst(),
        )
        wystawiona = adaptery.wystaw_fakture_rr(
            cfg,
            baza,
            rolnik_id=rolnik_id,
            data_nabycia=date(2027, 4, 15),
            data_wystawienia=date(2027, 4, 15),
            produkt="Pszenica",
            klasa_jakosc="klasa I",
            jednostka="t",
            ilosc="10",
            cena="1000,00",
            zwiazane_z_dostawa=True,
            dostawa_ciagla=False,
            kontekst=_kontekst(),
        )
        assert wystawiona.koszt_kpir == Decimal("10000.00")
        zaplata = adaptery.zaplac_fakture_rr(
            cfg,
            baza,
            faktura_rr_id=wystawiona.id,
            data_zaplaty=date(2027, 4, 20),
            forma="przelew",
            rachunek=RACHUNEK_ROLNIKA,
            tytul_przelewu=TYTUL_2027,
            kontekst=_kontekst(),
        )
        assert zaplata.ma_prawo_odliczenia
        assert zaplata.zwrot_w_kpir is None
        assert adaptery.lista_faktur_rr(cfg, baza, rok=2027, kontekst=_kontekst())[0].numer == "RR/2027/0001"
    finally:
        baza.close()


def test_adapter_zaplaty_bez_tytulu_zwrot_w_kpir(sciezka):
    cfg = _cfg(sciezka)
    baza = _baza_otwarta(sciezka)
    try:
        rolnik_id = adaptery.dodaj_rolnika_rr(
            cfg,
            baza,
            nazwa="Jan Kowalski",
            adres="Wieś 1, 00-001 Wieś",
            pesel="44051401458",
            nip=None,
            rachunek=RACHUNEK_ROLNIKA,
            data_oswiadczenia=date(2027, 1, 2),
            wskazany_w_ksef=False,
            kontekst=_kontekst(),
        )
        wystawiona = adaptery.wystaw_fakture_rr(
            cfg,
            baza,
            rolnik_id=rolnik_id,
            data_nabycia=date(2027, 4, 15),
            data_wystawienia=date(2027, 4, 15),
            produkt="Pszenica",
            klasa_jakosc="klasa I",
            jednostka="t",
            ilosc="10",
            cena="1000,00",
            zwiazane_z_dostawa=True,
            dostawa_ciagla=False,
            kontekst=_kontekst(),
        )
        zaplata = adaptery.zaplac_fakture_rr(
            cfg,
            baza,
            faktura_rr_id=wystawiona.id,
            data_zaplaty=date(2027, 4, 20),
            forma="przelew",
            rachunek=RACHUNEK_ROLNIKA,
            tytul_przelewu=None,
            kontekst=_kontekst(),
        )
        assert not zaplata.ma_prawo_odliczenia
        assert zaplata.zwrot_w_kpir == Decimal("700.00")
    finally:
        baza.close()


def test_cli_rolnik_lista_pokazuje_numer_i_nazwe(sciezka, capsys):
    # `rr rolnik lista` to ta sama usługa co lista rolników w oknie i na stronie; numer idzie do `rr wystaw --rolnik`.
    rolnik_id = _rolnik_cli(sciezka)
    capsys.readouterr()

    assert _cli(sciezka, "rr", "rolnik", "lista") == 0
    assert capsys.readouterr().out == f"{rolnik_id}\tJan Kowalski\tPESEL\n"


def test_rolnik_pesel_nie_idzie_argumentem_wiersza_polecen(sciezka):
    # Argument `--pesel` zostawiał PESEL w historii powłoki i w dzienniku systemd-run: program go odrzuca.
    with pytest.raises(SystemExit) as blad:
        _cli(
            sciezka, "rr", "rolnik", "dodaj", "--nazwa", "Jan Kowalski", "--adres", "Wieś 1, 00-001 Wieś",
            "--pesel", "44051401458", "--data-oswiadczenia", "2027-01-02",
        )
    assert blad.value.code == 2


def test_rolnik_bez_nip_czyta_pesel_ze_stdin_i_bez_wejscia_odmawia(sciezka, monkeypatch, capsys):
    argumenty = [
        "rr", "rolnik", "dodaj", "--nazwa", "Jan Kowalski", "--adres", "Wieś 1, 00-001 Wieś",
        "--data-oswiadczenia", "2027-01-02", "--wskazany-w-ksef", "nie",
    ]
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert _cli(sciezka, *argumenty) == 1
    assert "Podaj PESEL na wejściu standardowym" in capsys.readouterr().out

    monkeypatch.setattr(sys, "stdin", io.StringIO("44051401458\n"))
    assert _cli(sciezka, *argumenty) == 0
    baza = _baza(sciezka)
    try:
        assert baza.execute("SELECT pesel, nip FROM rolnik_ryczaltowy ORDER BY id DESC LIMIT 1").fetchone() == (
            "44051401458", None,
        )
    finally:
        baza.close()


def test_rolnik_bez_wskazania_ksef_odmawia_przed_zapisem(sciezka, monkeypatch):
    # Bez odpowiedzi o wskazanie w KSeF brak flagi to błąd argumentu (kod 2), a nie cicho zapisane „nie”.
    monkeypatch.setattr(sys, "stdin", io.StringIO("44051401458\n"))
    baza = _baza(sciezka)
    try:
        przed = baza.execute("SELECT COUNT(*) FROM rolnik_ryczaltowy").fetchone()
    finally:
        baza.close()
    with pytest.raises(SystemExit) as blad:
        _cli(
            sciezka, "rr", "rolnik", "dodaj", "--nazwa", "Jan Kowalski", "--adres", "Wieś 1, 00-001 Wieś",
            "--rachunek", RACHUNEK_ROLNIKA, "--data-oswiadczenia", "2027-01-02",
        )
    assert blad.value.code == 2
    baza = _baza(sciezka)
    try:
        assert baza.execute("SELECT COUNT(*) FROM rolnik_ryczaltowy").fetchone() == przed
    finally:
        baza.close()


def test_rr_wystaw_bez_data_wystawienia_odmawia_zamiast_zgadywac(sciezka):
    # Data wystawienia decyduje o serii numeru i miesiącu kosztu; brak daty to błąd argumentu, nie domyślna data nabycia.
    rolnik_id = _rolnik_cli(sciezka)
    with pytest.raises(SystemExit) as blad:
        _cli(
            sciezka, "rr", "wystaw", "--rolnik", str(rolnik_id), "--data-nabycia", "2026-12-30",
            "--produkt", "Pszenica konsumpcyjna", "--klasa-jakosc", "klasa I", "--jednostka", "t",
            "--ilosc", "10", "--cena", "1000,00", "--zwiazane-z-dostawa", "tak", "--dostawa-ciagla", "nie",
        )
    assert blad.value.code == 2


def test_rr_wystaw_seria_numeru_idzie_z_daty_wystawienia(sciezka, capsys):
    # Nabycie 30.12.2026, wystawienie 4.01.2027 (w terminie 7 dni): numer w serii roku 2027, nie 2026.
    rolnik_id = _rolnik_cli(sciezka)
    capsys.readouterr()
    assert _cli(
        sciezka, "rr", "wystaw", "--rolnik", str(rolnik_id), "--data-nabycia", "2026-12-30",
        "--data-wystawienia", "2027-01-04", "--produkt", "Pszenica konsumpcyjna", "--klasa-jakosc", "klasa I",
        "--jednostka", "t", "--ilosc", "10", "--cena", "1000,00", "--zwiazane-z-dostawa", "tak", "--dostawa-ciagla", "nie",
    ) == 0
    assert "Wystawiono fakturę VAT RR RR/2027/0001 " in capsys.readouterr().out


def _baza_otwarta(sciezka):
    return db.polacz(_cfg(sciezka).sciezka("baza_danych"))


def test_rr_wystaw_bez_wyboru_zwiazku_z_dostawa_odmawia_zamiast_zgadywac(sciezka):
    # Związek z dostawą decyduje o prawie do odliczenia zwrotu (art. 116 ust. 6 pkt 1). Bez wyboru tak albo nie
    # to błąd argumentu: dawniej flaga domyślnie znaczyła „związane” i program zgadywał.
    rolnik_id = _rolnik_cli(sciezka)
    with pytest.raises(SystemExit) as blad:
        _cli(
            sciezka, "rr", "wystaw", "--rolnik", str(rolnik_id), "--data-nabycia", "2027-04-15",
            "--data-wystawienia", "2027-04-15", "--produkt", "Pszenica konsumpcyjna", "--klasa-jakosc", "klasa I",
            "--jednostka", "t", "--ilosc", "10", "--cena", "1000,00",
        )
    assert blad.value.code == 2
    baza = _baza(sciezka)
    try:
        assert baza.execute("SELECT COUNT(*) FROM faktura_rr").fetchone()[0] == 0
    finally:
        baza.close()


def test_cli_korekta_wpisuje_sie_na_liste_z_oznaczeniem_i_numerem_faktury_korygowanej(sciezka, capsys):
    # Ręcznie: 10 t × 1000 zł = 10 000 zł netto, zwrot 700 zł. Korekta ceny do 100 zł: netto 1000 zł, zwrot 70 zł.
    # Oczywista omyłka, więc różnica netto −9000 zł idzie w KPiR kwietnia. Lista pokazuje fakturze stan po korekcie.
    rolnik_id = _rolnik_cli(sciezka)
    faktura_id = _wystaw_cli(sciezka, rolnik_id)
    capsys.readouterr()
    assert _cli(
        sciezka, "rr", "korekta", "--id", str(faktura_id), "--data", "2027-04-16",
        "--ilosc", "10", "--cena", "100", "--oczywista-omylka", "tak", "--przyczyna", "zła cena",
    ) == 0
    wyjscie = capsys.readouterr().out
    assert "Wystawiono fakturę VAT RR KOREKTA RR/2027/0002 do faktury" in wyjscie
    assert "Netto 10000.00 zł → 1000.00 zł, zwrot 700.00 zł → 70.00 zł." in wyjscie

    assert _cli(sciezka, "rr", "lista") == 0
    linie = capsys.readouterr().out.splitlines()
    pierwotna = next(linia for linia in linie if "\tRR/2027/0001\t" in linia)
    korekta = next(linia for linia in linie if "\tRR/2027/0002\t" in linia)
    assert pierwotna.split("\t")[4:7] == ["1000.00", "70.00", "1070.00"]
    assert korekta.endswith("KOREKTA faktury RR/2027/0001")


def test_cli_korekta_bez_wyboru_oczywistej_omylki_zatrzymuje_sie_z_komunikatem(sciezka, capsys):
    rolnik_id = _rolnik_cli(sciezka)
    faktura_id = _wystaw_cli(sciezka, rolnik_id)
    capsys.readouterr()
    assert _cli(
        sciezka, "rr", "korekta", "--id", str(faktura_id), "--data", "2027-04-16", "--ilosc", "10", "--cena", "100",
    ) == 1
    assert "oczywistej omyłki" in capsys.readouterr().out
    baza = _baza(sciezka)
    try:
        assert baza.execute("SELECT COUNT(*) FROM faktura_rr WHERE rodzaj = 'korekta'").fetchone()[0] == 0
    finally:
        baza.close()


def test_cli_cofnij_zaplate_z_odliczeniem_zdejmuje_wiersz_rejestru(sciezka, capsys):
    rolnik_id = _rolnik_cli(sciezka)
    faktura_id = _wystaw_cli(sciezka, rolnik_id)
    assert _cli(
        sciezka, "rr", "zaplac", "--id", str(faktura_id), "--data", "2027-04-20",
        "--forma", "przelew", "--rachunek", RACHUNEK_ROLNIKA, "--tytul", TYTUL_2027,
    ) == 0
    assert _rejestr(sciezka, "RR/2027/0001") == [("2027-04", "VAT_RR", "pelne", "10000.00", "700.00")]
    capsys.readouterr()
    assert _cli(sciezka, "rr", "cofnij-zaplate", "--id", str(faktura_id)) == 0
    assert "Cofnięto zapłatę faktury VAT RR RR/2027/0001: zwrot nie był w koszcie KPiR." in capsys.readouterr().out
    assert _rejestr(sciezka, "RR/2027/0001") == []
