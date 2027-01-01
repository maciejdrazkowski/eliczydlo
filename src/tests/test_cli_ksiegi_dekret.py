"""`ksiegi dekret sprzedaz|zakup` i `ksiegi rozrachunki domknij` z wiersza
poleceń.

Zamyka lukę opisaną w: pięć funkcji usługowych
`uslugi.ksiegi_dokumenty` (dekretacja sprzedaży i zakupu, storno, domknięcie
rozrachunków, kompozycja wystawienia) miało dotąd JEDNEGO wołającego —
pytest. Te testy jadą przez `main(argv)`, czyli tą samą drogą, którą
uruchamia właściciel — nie wołają usługi bezpośrednio.

Wymaganie: `--odliczenie` i `--srodek-trwaly`
w `ksiegi dekret zakup` są OBOWIĄZKOWE, bez wartości domyślnej w żadnej
warstwie — żadnej z tych odpowiedzi nie da się wyprowadzić z faktury ani
z numeru konta kosztu."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.kpir.model import NAZWA_SPRZEDAWCY_TESTOWEGO
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, wstaw_rachunek_wlasny_domyslny
from tests.test_rejestr_vat_model import plik_xml_zakupu

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_SPRZEDAZ = date(2027, 3, 10)
_TERMIN = date(2027, 3, 24)
_NIP_ODBIORCY = "1111111111"


@pytest.fixture
def spolka(tmp_path: Path) -> Path:
    """Spółka z o.o. założona procedurą startu, z okresem obrotowym i
    planem kont zasianym przez CLI — jak w `test_cli_ksiegi_amortyzacja.py`,
    żeby ścieżka polecenia była pełna, nie tylko usługowa."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    plik = wynik.plik_config
    assert main(["--config", str(plik), "ksiegi", "okres", "otworz",
                 "--nazwa", "2027", "--od", _START.isoformat(),
                 "--do", _KONIEC.isoformat()]) == 0
    main(["--config", str(plik), "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", _START.isoformat()])
    assert main(["--config", str(plik), "ksiegi", "konto", "zasiej",
                 "--od", _START.isoformat()]) == 0
    return plik


def _baza(plik: Path) -> Path:
    return plik.parent / "dane" / "eliczydlo.db"


def _wstaw_fakture_zakupu(plik: Path, *, waluta: str = "PLN") -> int:
    """Faktura zakupu z dowodem w rejestrze dokumentów — netto 1000,00,
    VAT 230,00, brutto 1230,00. Wzorowana na `_wstaw_fakture_zakupu` z
    `test_uslugi_ksiegi_dokumenty.py`."""
    conn = db.polacz(_baza(plik))
    try:
        cur = conn.execute(
            """
            INSERT INTO faktura_zakupu (
                nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
                nabywca_nip, data_wystawienia, data_przyjecia_ksef,
                data_nadania_numeru, data_trwalego_zapisu, netto, vat,
                brutto, waluta, sciezka_xml, hash_sha256_ksef, status_walidacji_xsd
            ) VALUES ('KSEF-1', 'FZ 7/2027', ?, 'Dostawca sp. j.', ?, ?, ?,
                      ?, ?, '1000.00', '230.00', '1230.00', ?,
                      'zakup.xml', 'hash-zakup', 'ok')
            """,
            (
                _NIP_ODBIORCY,
                NIP_TESTOWY,
                _SPRZEDAZ.isoformat(),
                _SPRZEDAZ.isoformat(),
                _SPRZEDAZ.isoformat(),
                _SPRZEDAZ.isoformat(),
                waluta,
            ),
        )
        faktura_id = int(cur.lastrowid or 0)
        # Zakup z KSeF dostaje realny plik XML: bez niego zasilanie odmawia odliczenia.
        sciezka_xml = plik_xml_zakupu(conn, f"zakup-{faktura_id}")
        conn.execute(
            "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
            (sciezka_xml, faktura_id),
        )
        conn.execute(
            """
            INSERT INTO dokument (rodzaj, numer_dokumentu, sciezka, zrodlo,
                                  encja_typ, encja_id)
            VALUES ('faktura_zakupu', 'FZ 7/2027', ?, 'ksef',
                    'faktura_zakupu', ?)
            """,
            (sciezka_xml, faktura_id),
        )
        conn.commit()
        return faktura_id
    finally:
        conn.close()


def _wstaw_fakture_sprzedazy(plik: Path) -> int:
    """Wystawiona faktura sprzedaży wraz z pozycją i dowodem — jak
    `_wstaw_fakture_sprzedazy` z `test_uslugi_ksiegi_dokumenty.py`."""
    conn = db.polacz(_baza(plik))
    try:
        numer = "FV/2027/1"
        cur = conn.execute(
            """
            INSERT INTO faktura_sprzedazy (
                numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
                sprzedawca_nip, nabywca_nip, nabywca_nazwa, tryb_vat,
                netto, vat, brutto, status, tryb_wystawienia, sciezka_xml
            ) VALUES (?, 2027, 1, ?, ?, ?, ?, ?, 'vat', '1000.00', '230.00',
                      '1230.00', 'przyjeta', 'online', ?)
            """,
            (
                numer,
                _SPRZEDAZ.isoformat(),
                _SPRZEDAZ.isoformat(),
                NIP_TESTOWY,
                _NIP_ODBIORCY,
                "Gmina Testowa",
                f"20_BIEZACE/2027/sprzedaz/{numer.replace('/', '_')}.xml",
            ),
        )
        faktura_id = int(cur.lastrowid or 0)
        conn.execute(
            """
            INSERT INTO pozycja_faktury_sprzedazy (
                faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                stawka_vat, kwota_vat, wartosc_brutto
            ) VALUES (?, 1, 'Usługa testowa', '1', 'szt', '1000.00',
                      '1000.00', '23', '230.00', '1230.00')
            """,
            (faktura_id,),
        )
        conn.execute(
            """
            INSERT INTO dokument (
                rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu,
                kwota_brutto, sciezka, zrodlo, encja_typ, encja_id
            ) VALUES ('faktura_sprzedazy', ?, ?, ?, '1230.00', ?,
                      'wystawienie', 'faktura_sprzedazy', ?)
            """,
            (
                numer,
                _NIP_ODBIORCY,
                _SPRZEDAZ.isoformat(),
                f"20_BIEZACE/2027/sprzedaz/{numer.replace('/', '_')}.xml",
                faktura_id,
            ),
        )
        conn.commit()
        return faktura_id
    finally:
        conn.close()


def _liczba(plik: Path, zapytanie: str, *params: object) -> int:
    conn = db.polacz(_baza(plik))
    try:
        return int(conn.execute(zapytanie, params).fetchone()[0])
    finally:
        conn.close()


# ---------------------------------------------------------------------
# MUTACJA-DOWOD 1: --srodek-trwaly obowiązkowy, bez wartości domyślnej
# ---------------------------------------------------------------------


def test_zakup_bez_srodka_trwalego_konczy_sie_bledem_argparse(
    spolka: Path,
) -> None:
    """Mutacja-dowód: przywrócenie domyślnika `srodek_trwaly: bool = False`
    w `ksiegi_dokumenty.py:305` czerwieni DOKŁADNIE ten jeden test — bez
    domyślnika argparse odmawia PRZED parsowaniem reszty polecenia, więc
    w bazie nie powstaje ani jeden wiersz."""
    faktura_id = _wstaw_fakture_zakupu(spolka)

    with pytest.raises(SystemExit) as exc:
        main([
            "--config", str(spolka), "ksiegi", "dekret", "zakup",
            "--faktura-id", str(faktura_id), "--konto-kosztu", "402",
            "--termin", _TERMIN.isoformat(), "--odliczenie", "pelne",
        ])
    assert exc.value.code != 0

    assert _liczba(spolka, "SELECT COUNT(*) FROM dekret") == 0
    assert _liczba(spolka, "SELECT COUNT(*) FROM rejestr_vat_zakup") == 0


def test_zakup_bez_odliczenia_konczy_sie_bledem_argparse(
    spolka: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Bliźniak testu o `--srodek-trwaly`: bez `--odliczenie` argparse odmawia przed zapisem i
    nazywa brakującą opcję. Domyślnik `default="pelne"` puściłby zakup bez wyboru odliczenia
    (np. samochodu osobowego ze 100 % VAT naliczonego), a testy z jawnym `--odliczenie` tego nie łapią."""
    faktura_id = _wstaw_fakture_zakupu(spolka)

    with pytest.raises(SystemExit) as exc:
        main([
            "--config", str(spolka), "ksiegi", "dekret", "zakup",
            "--faktura-id", str(faktura_id), "--konto-kosztu", "402",
            "--termin", _TERMIN.isoformat(), "--srodek-trwaly", "nie",
        ])
    assert exc.value.code != 0
    assert "--odliczenie" in capsys.readouterr().err

    assert _liczba(spolka, "SELECT COUNT(*) FROM dekret") == 0
    assert _liczba(spolka, "SELECT COUNT(*) FROM rejestr_vat_zakup") == 0


# ---------------------------------------------------------------------
# MUTACJA-DOWOD 2: proporcja obowiązkowa przy odliczeniu częściowym
# ---------------------------------------------------------------------


def test_zakup_odliczenie_czesciowe_bez_proporcji_odmawia_przed_zapisem(
    spolka: Path, capsys
) -> None:
    """`rejestr_vat.model.zasilanie_zakup` waliduje `proporcja` PRZED
    swoją własną transakcją (dokumentacja funkcji) — awaria propaguje się
    bez zmiany typu przez zewnętrzną transakcję `zadekretuj_fakture_zakupu`,
    więc wycofuje też już utworzony dekret. Zero wierszy w obu tabelach."""
    faktura_id = _wstaw_fakture_zakupu(spolka)

    assert main([
        "--config", str(spolka), "ksiegi", "dekret", "zakup",
        "--faktura-id", str(faktura_id), "--konto-kosztu", "402",
        "--termin", _TERMIN.isoformat(), "--odliczenie", "czesciowe",
        "--podstawa-czesciowego", "art90", "--srodek-trwaly", "nie",
    ]) == 1
    assert "BŁĄD: prawo_do_odliczenia='czesciowe' wymaga 'proporcja'" in capsys.readouterr().out

    assert _liczba(spolka, "SELECT COUNT(*) FROM dekret") == 0
    assert _liczba(spolka, "SELECT COUNT(*) FROM rejestr_vat_zakup") == 0


def test_zakup_proporcja_z_przecinkiem_to_polowa_odliczenia(spolka: Path) -> None:
    """`--proporcja 0,5` to 50 %, tak samo jak `0.5` i jak okno. Dane fikcyjne: VAT 230,00, połowa to 115,00."""
    faktura_id = _wstaw_fakture_zakupu(spolka)

    assert main([
        "--config", str(spolka), "ksiegi", "dekret", "zakup",
        "--faktura-id", str(faktura_id), "--konto-kosztu", "402",
        "--termin", _TERMIN.isoformat(), "--odliczenie", "czesciowe",
        "--proporcja", "0,5", "--podstawa-czesciowego", "art90", "--srodek-trwaly", "nie",
    ]) == 0

    conn = db.polacz(_baza(spolka))
    try:
        proporcja, k_43 = conn.execute(
            "SELECT proporcja_odliczenia, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
            (faktura_id,),
        ).fetchone()
    finally:
        conn.close()
    assert Decimal(proporcja) == Decimal("0.5")
    assert Decimal(k_43) == Decimal("115.00")


def test_zakup_proporcja_50_bez_procent_to_odmowa_bez_sladu_stosu(spolka: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """`50` bez znaku % to odmowa w komunikacie `BŁĄD`, a nie ślad stosu; zero dekretów i wierszy."""
    faktura_id = _wstaw_fakture_zakupu(spolka)

    assert main([
        "--config", str(spolka), "ksiegi", "dekret", "zakup",
        "--faktura-id", str(faktura_id), "--konto-kosztu", "402",
        "--termin", _TERMIN.isoformat(), "--odliczenie", "czesciowe",
        "--podstawa-czesciowego", "art90", "--proporcja", "50", "--srodek-trwaly", "nie",
    ]) == 1

    assert "BŁĄD" in capsys.readouterr().out
    assert _liczba(spolka, "SELECT COUNT(*) FROM dekret") == 0
    assert _liczba(spolka, "SELECT COUNT(*) FROM rejestr_vat_zakup") == 0


# ---------------------------------------------------------------------
# MUTACJA-DOWOD 3: srodek_trwaly rozstrzyga K_40/K_41 kontra K_42/K_43
# ---------------------------------------------------------------------


def test_zakup_srodek_trwaly_tak_idzie_do_k40_k41(spolka: Path) -> None:
    faktura_id = _wstaw_fakture_zakupu(spolka)

    assert main([
        "--config", str(spolka), "ksiegi", "dekret", "zakup",
        "--faktura-id", str(faktura_id), "--konto-kosztu", "010",
        "--termin", _TERMIN.isoformat(), "--odliczenie", "pelne",
        "--srodek-trwaly", "tak",
    ]) == 0

    conn = db.polacz(_baza(spolka))
    try:
        conn.row_factory = sqlite3.Row
        wiersz = conn.execute(
            "SELECT srodek_trwaly, k_40, k_41, k_42, k_43 FROM rejestr_vat_zakup"
            " WHERE faktura_zakupu_id = ?",
            (faktura_id,),
        ).fetchone()
    finally:
        conn.close()
    assert wiersz["srodek_trwaly"] == 1
    assert wiersz["k_40"] is not None and wiersz["k_41"] is not None
    assert wiersz["k_42"] is None and wiersz["k_43"] is None


def test_zakup_srodek_trwaly_nie_idzie_do_k42_k43(spolka: Path) -> None:
    faktura_id = _wstaw_fakture_zakupu(spolka)

    assert main([
        "--config", str(spolka), "ksiegi", "dekret", "zakup",
        "--faktura-id", str(faktura_id), "--konto-kosztu", "402",
        "--termin", _TERMIN.isoformat(), "--odliczenie", "pelne",
        "--srodek-trwaly", "nie",
    ]) == 0

    conn = db.polacz(_baza(spolka))
    try:
        conn.row_factory = sqlite3.Row
        wiersz = conn.execute(
            "SELECT srodek_trwaly, k_40, k_41, k_42, k_43 FROM rejestr_vat_zakup"
            " WHERE faktura_zakupu_id = ?",
            (faktura_id,),
        ).fetchone()
    finally:
        conn.close()
    assert wiersz["srodek_trwaly"] == 0
    assert wiersz["k_42"] is not None and wiersz["k_43"] is not None
    assert wiersz["k_40"] is None and wiersz["k_41"] is None


# ---------------------------------------------------------------------
# MUTACJA-DOWOD 4: suma Wn = suma Ma dla dekretu powstałego z CLI
# ---------------------------------------------------------------------


def test_zakup_dekret_ma_zbilansowane_zapisy(spolka: Path) -> None:
    faktura_id = _wstaw_fakture_zakupu(spolka)

    assert main([
        "--config", str(spolka), "ksiegi", "dekret", "zakup",
        "--faktura-id", str(faktura_id), "--konto-kosztu", "402",
        "--termin", _TERMIN.isoformat(), "--odliczenie", "pelne",
        "--srodek-trwaly", "nie",
    ]) == 0

    conn = db.polacz(_baza(spolka))
    try:
        dekret_id = conn.execute(
            "SELECT id FROM dekret ORDER BY id DESC LIMIT 1"
        ).fetchone()[0]
        wn, ma = conn.execute(
            "SELECT SUM(CASE strona WHEN 'Wn' THEN kwota_grosze ELSE 0 END),"
            "       SUM(CASE strona WHEN 'Ma' THEN kwota_grosze ELSE 0 END)"
            "  FROM zapis WHERE dekret_id = ?",
            (dekret_id,),
        ).fetchone()
    finally:
        conn.close()
    assert wn == ma
    assert wn > 0


# ---------------------------------------------------------------------
# Droga sprzedaży i domknięcia rozrachunków
# ---------------------------------------------------------------------


def test_dekret_sprzedaz_z_cli(spolka: Path, capsys) -> None:
    faktura_id = _wstaw_fakture_sprzedazy(spolka)

    assert main([
        "--config", str(spolka), "ksiegi", "dekret", "sprzedaz",
        "--faktura-id", str(faktura_id), "--konto-przychodu", "700",
        "--termin", _TERMIN.isoformat(),
    ]) == 0
    wyjscie = capsys.readouterr().out
    assert "zadekretowana" in wyjscie

    assert _liczba(spolka, "SELECT COUNT(*) FROM dekret") == 1
    assert _liczba(spolka, "SELECT COUNT(*) FROM rozrachunek") == 1


def test_rozrachunki_domknij_bez_pozycji_wypisuje_komunikat(
    spolka: Path, capsys
) -> None:
    """Brak pozycji wyciągu do domknięcia — polecenie działa (kod 0) i
    mówi to wprost, zamiast milczeć."""
    assert main(["--config", str(spolka), "ksiegi", "rozrachunki", "domknij"]) == 0
    assert "Brak pozycji" in capsys.readouterr().out


# ---------------------------------------------------------------------
# `ksiegi rozrachunki domknij` — dekret
# wpłaty i rozliczenie rozrachunku RAZEM ALBO WCALE
#
# Jedyny test tego polecenia mierzył dotąd komunikat „Brak pozycji" na
# PUSTYM wejściu — czyli ścieżkę, na której polecenie nic nie robi. Te
# dwa testy mierzą ścieżkę, na której robi wszystko, i tę, na której
# pada w środku.
# ---------------------------------------------------------------------

_ZAPLATA = date(2027, 3, 20)
_RACHUNEK_WLASNY = "PL61109010140000071219812874"


class _AwariaAtrapy(RuntimeError):
    """Awaria wstrzyknięta między dekret wpłaty a rozliczenie."""


def _wstaw_pozycje_wyciagu(plik: Path, *, faktura_id: int) -> int:
    """Pozycja wyciągu, którą `bank.dopasowanie` już związał z fakturą —
    wstawiona wprost, bo przedmiotem pomiaru jest DOMKNIĘCIE, nie
    dopasowanie bankowe (ma własne testy w `test_bank_*`)."""
    conn = db.polacz(_baza(plik))
    try:
        cur = conn.execute(
            """
            INSERT INTO wyciag_pozycja (
                rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
                typ_zrodla, hash_pozycji, faktura_sprzedazy_id,
                pewnosc_dopasowania
            ) VALUES (?, ?, '1230.00', 'Zapłata FV/2027/1', 'wyciag.mt940',
                      'mt940', ?, ?, 'pewne')
            """,
            (
                _RACHUNEK_WLASNY,
                _ZAPLATA.isoformat(),
                f"hash-{faktura_id}",
                faktura_id,
            ),
        )
        conn.commit()
        return int(cur.lastrowid or 0)
    finally:
        conn.close()


def _stan_ksiag(plik: Path) -> dict[str, int]:
    """Liczby wierszy w tabelach, które domknięcie rozrachunku tyka."""
    return {
        tabela: _liczba(plik, f"SELECT COUNT(*) FROM {tabela}")  # noqa: S608
        for tabela in ("dekret", "zapis", "rozliczenie_rozrachunku", "rozrachunek")
    }


def test_rozrachunki_domknij_z_cli_domyka_dopasowana_pozycje(
    spolka: Path, capsys
) -> None:
    """Droga pełna, przez `main(argv)`: faktura → dekret sprzedaży →
    pozycja wyciągu → `ksiegi rozrachunki domknij`.

    Dowodem NIE jest komunikat, tylko cztery SELECT-y: powstał drugi
    dekret (wpłaty), doszły jego zapisy, powstał dokładnie jeden wiersz
    `rozliczenie_rozrachunku` i wskazuje TĘ pozycję wyciągu."""
    faktura_id = _wstaw_fakture_sprzedazy(spolka)
    assert main([
        "--config", str(spolka), "ksiegi", "dekret", "sprzedaz",
        "--faktura-id", str(faktura_id), "--konto-przychodu", "700",
        "--termin", _TERMIN.isoformat(),
    ]) == 0
    pozycja_id = _wstaw_pozycje_wyciagu(spolka, faktura_id=faktura_id)
    przed = _stan_ksiag(spolka)

    assert main([
        "--config", str(spolka), "ksiegi", "rozrachunki", "domknij"
    ]) == 0

    po = _stan_ksiag(spolka)
    assert po["dekret"] == przed["dekret"] + 1, "nie powstał dekret wpłaty"
    assert po["zapis"] > przed["zapis"], "dekret wpłaty nie ma zapisów"
    assert po["rozliczenie_rozrachunku"] == przed["rozliczenie_rozrachunku"] + 1
    assert po["rozrachunek"] == przed["rozrachunek"], (
        "domknięcie nie ma prawa otwierać nowego rozrachunku"
    )

    assert _liczba(
        spolka,
        "SELECT COUNT(*) FROM rozliczenie_rozrachunku WHERE wyciag_pozycja_id = ?",
        pozycja_id,
    ) == 1, "rozliczenie nie wskazuje pozycji wyciągu jako dowodu zapłaty"

    wyjscie = capsys.readouterr().out
    assert "Brak pozycji" not in wyjscie


def test_domkniecie_awarii_miedzy_dekretem_a_rozliczeniem_nie_zostawia_niczego(
    spolka: Path, monkeypatch
) -> None:
    """Awaria PO dekrecie wpłaty, a PRZED
    rozliczeniem rozrachunku, nie ma prawa zostawić w księgach ani
    jednego wiersza.

    Bez `with transakcja(conn)` w ciele pętli `domknij_rozrachunki_z_
    wyciagu` obie funkcje domenowe otwierały własne transakcje
    ZEWNĘTRZNE, więc dekret wpłaty commitował się przed rozliczeniem —
    ten test wtedy czerwieni się na `po == przed`, pokazując dekret i
    dwa zapisy zdejmujące należność, o której rozrachunek nic nie wie.

    Awaria jest wstrzyknięta w `ksiegi.rozrachunki.rozlicz`, czyli w
    ostatnim ogniwie pary — nie w kodzie usługi, żeby test nie mierzył
    własnej atrapy zamiast atomowości."""
    faktura_id = _wstaw_fakture_sprzedazy(spolka)
    assert main([
        "--config", str(spolka), "ksiegi", "dekret", "sprzedaz",
        "--faktura-id", str(faktura_id), "--konto-przychodu", "700",
        "--termin", _TERMIN.isoformat(),
    ]) == 0
    _wstaw_pozycje_wyciagu(spolka, faktura_id=faktura_id)
    przed = _stan_ksiag(spolka)

    def _atrapa(*args, **kwargs):
        raise _AwariaAtrapy("atrapa: rozliczenie nie przechodzi")

    monkeypatch.setattr(ksiegi_rozrachunki, "rozlicz", _atrapa)

    with pytest.raises(_AwariaAtrapy):
        main(["--config", str(spolka), "ksiegi", "rozrachunki", "domknij"])

    assert _stan_ksiag(spolka) == przed, (
        "awaria między dekretem wpłaty a rozliczeniem zostawiła ślad w "
        "księgach — dekret wpłaty bez rozliczenia zdejmuje należność, o "
        "której rozrachunek nic nie wie"
    )


# ---------------------------------------------------------------------
# `ksiegi rozrachunki domknij`: zobowiązanie w walucie obcej (art. 15a CIT)
#
# Liczby z faktury i z przepisu: zakup 1000,00 EUR netto i 230,00 EUR VAT,
# brutto 1230,00 EUR, kurs NBP z dnia powstania 4,3100 zł za EUR, więc
# zobowiązanie w złotych 1230 x 4,31 = 5301,30 zł. Zapłata z rachunku w złotych
# 5350,00 zł daje różnicę 5350,00 - 5301,30 = 48,70 zł, koszt finansowy na koncie
# 755 (art. 15a ust. 3 pkt 2). Zapłata 5250,00 zł jest mniejsza od zobowiązania,
# więc faktura zostaje otwarta, a pozycja wyciągu wraca do człowieka.
# ---------------------------------------------------------------------


def _rachunek_pln(plik: Path) -> None:
    """Rachunek własny w złotych: bez kartoteki program nie zna waluty wyciągu
    i odmawia liczenia różnicy kursowej."""
    conn = db.polacz(_baza(plik))
    try:
        wstaw_rachunek_wlasny_domyslny(conn, iban=_RACHUNEK_WLASNY)
        conn.execute("UPDATE rachunek_bankowy SET waluta = 'PLN'")
        conn.commit()
    finally:
        conn.close()


def _wstaw_zakup_eur(plik: Path) -> int:
    """Faktura zakupu w EUR z kursem NBP 4,3100 z dnia poprzedzającego wystawienie,
    tak jak zapisuje ją odbiór KSeF."""
    conn = db.polacz(_baza(plik))
    try:
        cur = conn.execute(
            """
            INSERT INTO faktura_zakupu (
                nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
                nabywca_nip, data_wystawienia, data_przyjecia_ksef,
                data_nadania_numeru, data_trwalego_zapisu, netto, vat,
                brutto, waluta, sciezka_xml, hash_sha256_ksef,
                kurs_nbp, tabela_nbp, status_walidacji_xsd
            ) VALUES ('KSEF-EUR', 'FZ EUR/2027', ?, 'Dostawca sp. j.', ?, ?, ?,
                      ?, ?, '1000.00', '230.00', '1230.00', 'EUR',
                      'zakup-eur.xml', 'hash-eur', '4,3100', '173/A/NBP/2027', 'ok')
            """,
            (
                _NIP_ODBIORCY,
                NIP_TESTOWY,
                _SPRZEDAZ.isoformat(),
                _SPRZEDAZ.isoformat(),
                _SPRZEDAZ.isoformat(),
                _SPRZEDAZ.isoformat(),
            ),
        )
        faktura_id = int(cur.lastrowid or 0)
        sciezka_xml = plik_xml_zakupu(conn, f"zakup-{faktura_id}")
        conn.execute(
            "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
            (sciezka_xml, faktura_id),
        )
        conn.execute(
            """
            INSERT INTO dokument (rodzaj, numer_dokumentu, sciezka, zrodlo,
                                  encja_typ, encja_id)
            VALUES ('faktura_zakupu', 'FZ EUR/2027', ?, 'ksef',
                    'faktura_zakupu', ?)
            """,
            (sciezka_xml, faktura_id),
        )
        conn.commit()
        return faktura_id
    finally:
        conn.close()


def _zadekretuj_zakup(plik: Path, faktura_id: int) -> None:
    assert main([
        "--config", str(plik), "ksiegi", "dekret", "zakup",
        "--faktura-id", str(faktura_id), "--konto-kosztu", "402",
        "--termin", _TERMIN.isoformat(),
        "--odliczenie", "pelne", "--srodek-trwaly", "nie",
    ]) == 0


def _wstaw_zaplate_zakupu(plik: Path, *, faktura_id: int, kwota: str) -> None:
    """Pozycja wyciągu z rachunku własnego, który bank już związał z fakturą zakupu."""
    conn = db.polacz(_baza(plik))
    try:
        conn.execute(
            """
            INSERT INTO wyciag_pozycja (
                rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
                typ_zrodla, hash_pozycji, faktura_zakupu_id, pewnosc_dopasowania
            ) VALUES (?, ?, ?, 'Zapłata FZ EUR/2027', 'wyciag.mt940', 'mt940', ?, ?, 'pewne')
            """,
            (_RACHUNEK_WLASNY, _ZAPLATA.isoformat(), kwota, f"hash-zakup-{kwota}", faktura_id),
        )
        conn.commit()
    finally:
        conn.close()


def test_rozrachunki_domknij_zobowiazanie_eur_wyzsze_w_zlotych_ksieguje_roznice_na_755(
    spolka: Path,
) -> None:
    """Zapłata 5350,00 zł za zobowiązanie 5301,30 zł: faktura zamknięta, różnica 48,70 zł na 755.

    Dowodem są zapisy ostatniego dekretu (dekretu różnicy), a nie komunikat."""
    _rachunek_pln(spolka)
    faktura_id = _wstaw_zakup_eur(spolka)
    _zadekretuj_zakup(spolka, faktura_id)
    _wstaw_zaplate_zakupu(spolka, faktura_id=faktura_id, kwota="-5350.00")
    przed = _stan_ksiag(spolka)

    assert main(["--config", str(spolka), "ksiegi", "rozrachunki", "domknij"]) == 0

    po = _stan_ksiag(spolka)
    assert po["dekret"] == przed["dekret"] + 2, "dekret wpłaty i dekret różnicy powinny powstać"
    assert po["rozliczenie_rozrachunku"] == przed["rozliczenie_rozrachunku"] + 1
    conn = db.polacz(_baza(spolka))
    try:
        rozrachunek_id = int(conn.execute("SELECT id FROM rozrachunek").fetchone()[0])
        assert ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).rozliczony
        dekret_roznicy = int(conn.execute("SELECT MAX(id) FROM dekret").fetchone()[0])
        pozycje = [
            (p.konto_numer, p.strona, p.kwota)
            for p in ksiegi_dziennik.pozycje_dekretu(conn, dekret_roznicy)
        ]
    finally:
        conn.close()
    assert pozycje == [("755", "Wn", Decimal("48.70")), ("130", "Ma", Decimal("48.70"))]


def test_rozrachunki_domknij_zobowiazanie_eur_nizsze_w_zlotych_zostaje_w_wyciagu(
    spolka: Path, capsys
) -> None:
    """Zapłata 5250,00 zł poniżej zobowiązania 5301,30 zł: nic nie powstaje, faktura
    zostaje otwarta, a wyjście mówi, dlaczego pozycja została pominięta."""
    _rachunek_pln(spolka)
    faktura_id = _wstaw_zakup_eur(spolka)
    _zadekretuj_zakup(spolka, faktura_id)
    _wstaw_zaplate_zakupu(spolka, faktura_id=faktura_id, kwota="-5250.00")
    przed = _stan_ksiag(spolka)
    capsys.readouterr()

    assert main(["--config", str(spolka), "ksiegi", "rozrachunki", "domknij"]) == 0

    wyjscie = capsys.readouterr().out
    assert "POMINIĘTA" in wyjscie
    assert "mniejsza niż zobowiązanie" in wyjscie
    assert _stan_ksiag(spolka) == przed
    conn = db.polacz(_baza(spolka))
    try:
        rozrachunek_id = int(conn.execute("SELECT id FROM rozrachunek").fetchone()[0])
        assert not ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).rozliczony
    finally:
        conn.close()


# ---------------------------------------------------------------------
# Faktura od sprzedawcy testowego KSeF —
# ODMOWA z kodem 1, nie ślad stosu
# ---------------------------------------------------------------------


def _wstaw_fakture_zakupu_testowa(plik: Path) -> int:
    """Faktura zakupu od sprzedawcy syntetycznego środowiska testowego
    KSeF — ta sama droga wstawienia, co `_wstaw_fakture_zakupu`, z jedną
    zmienioną kolumną: `sprzedawca_nazwa`."""
    conn = db.polacz(_baza(plik))
    try:
        cur = conn.execute(
            """
            INSERT INTO faktura_zakupu (
                nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
                nabywca_nip, data_wystawienia, data_przyjecia_ksef,
                data_nadania_numeru, data_trwalego_zapisu, netto, vat,
                brutto, waluta, sciezka_xml, hash_sha256_ksef
            ) VALUES ('KSEF-T', 'FZ T/2027', ?, ?, ?, ?, ?, ?, ?,
                      '1000.00', '230.00', '1230.00', 'PLN',
                      'zakup-testowy.xml', 'hash-testowy')
            """,
            (
                _NIP_ODBIORCY,
                NAZWA_SPRZEDAWCY_TESTOWEGO,
                NIP_TESTOWY,
                _SPRZEDAZ.isoformat(),
                _SPRZEDAZ.isoformat(),
                _SPRZEDAZ.isoformat(),
                _SPRZEDAZ.isoformat(),
            ),
        )
        faktura_id = int(cur.lastrowid or 0)
        conn.execute(
            """
            INSERT INTO dokument (rodzaj, numer_dokumentu, sciezka, zrodlo,
                                  encja_typ, encja_id)
            VALUES ('faktura_zakupu', 'FZ T/2027', 'zakup-testowy.xml',
                    'ksef', 'faktura_zakupu', ?)
            """,
            (faktura_id,),
        )
        conn.commit()
        return faktura_id
    finally:
        conn.close()


def test_dekret_zakup_faktury_testowej_odmawia_kodem_1_z_droga_wyjscia(
    spolka: Path, capsys
) -> None:
    """Bez `except FakturyError` (odmowa `faktury.faktura_testowa`) w
    handlerze `ksiegi dekret zakup` polecenie kończyło się ŚLADEM STOSU
    (`main` łapie wyłącznie trzy wyjątki bazy), a nie odmową — ten test
    czerwieni się wtedy na `pytest.raises` zamiast kodu 1.

    Mierzone są trzy rzeczy naraz, bo są jedną odpowiedzią: kod wyjścia
    1, komunikat z DROGĄ WYJŚCIA (`ksef pomin`) i brak jakiegokolwiek
    śladu w bazie."""
    faktura_id = _wstaw_fakture_zakupu_testowa(spolka)
    wpisy_przed = _liczba(spolka, "SELECT COUNT(*) FROM dziennik_zdarzen")

    kod = main([
        "--config", str(spolka), "ksiegi", "dekret", "zakup",
        "--faktura-id", str(faktura_id), "--konto-kosztu", "402",
        "--termin", _TERMIN.isoformat(), "--odliczenie", "pelne",
        "--srodek-trwaly", "nie",
    ])

    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD:" in wyjscie
    assert "CO ZROBIĆ" in wyjscie
    assert "ksef pomin" in wyjscie

    assert _liczba(spolka, "SELECT COUNT(*) FROM dekret") == 0
    assert _liczba(spolka, "SELECT COUNT(*) FROM rejestr_vat_zakup") == 0
    # Odmowa PRZED transakcją jest NIEMA:
    # program nic nie zmienił, więc nie ma o czym świadczyć w dzienniku.
    assert _liczba(spolka, "SELECT COUNT(*) FROM dziennik_zdarzen") == wpisy_przed


def test_dekret_zakup_w_walucie_obcej_z_kursem_z_faktury_wypisuje_kurs(
    spolka: Path, capsys
) -> None:
    """Faktura zakupu w EUR z kursem w fakturze (9.03.2027, dzień przed wystawieniem):
    polecenie księguje dekret w złotych, wypisuje kurs i jego tabelę i zasila rejestr VAT
    tą samą kwotą. Ręcznie: 1000,00 x 4,3100 = 4310,00 zł; 230,00 x 4,3100 = 991,30 zł.
    Kurs jest w fakturze, więc sieć nie jest potrzebna."""
    faktura_id = _wstaw_fakture_zakupu(spolka, waluta="EUR")
    conn = db.polacz(_baza(spolka))
    conn.execute(
        "UPDATE faktura_zakupu SET kurs_nbp = '4,3100', tabela_nbp = '173/A/NBP/2027' WHERE id = ?",
        (faktura_id,),
    )
    conn.commit()
    conn.close()

    assert main([
        "--config", str(spolka), "ksiegi", "dekret", "zakup",
        "--faktura-id", str(faktura_id), "--konto-kosztu", "402",
        "--termin", _TERMIN.isoformat(), "--odliczenie", "pelne",
        "--srodek-trwaly", "nie",
    ]) == 0

    wyjscie = capsys.readouterr().out
    assert "kurs EUR 4,3100 (tabela 173/A/NBP/2027, dzień kursu 2027-03-09, z faktury)" in wyjscie
    assert "zasilono rejestr VAT (zakup)" in wyjscie
    assert _liczba(spolka, "SELECT COUNT(*) FROM dekret") == 1
    assert _liczba(spolka, "SELECT COUNT(*) FROM dekret_kurs_waluty") == 1


def test_dekret_zakup_zwyklej_faktury_wypisuje_rejestr_vat(
    spolka: Path, capsys
) -> None:
    """Druga strona tej samej decyzji: skoro faktura testowa nie wchodzi
    do ksiąg, to każdy dekret zakupu, który POWSTAŁ, ma wiersz rejestru
    VAT — i polecenie mówi jego id.

    Ten test pilnuje usuniętej gałęzi `else` z komunikatem „rejestr VAT
    NIE zasilony": była martwa i mówiła nieprawdę o dokumencie, którego
    program już nie tworzy."""
    faktura_id = _wstaw_fakture_zakupu(spolka)

    assert main([
        "--config", str(spolka), "ksiegi", "dekret", "zakup",
        "--faktura-id", str(faktura_id), "--konto-kosztu", "402",
        "--termin", _TERMIN.isoformat(), "--odliczenie", "pelne",
        "--srodek-trwaly", "nie",
    ]) == 0

    wyjscie = capsys.readouterr().out
    assert "zasilono rejestr VAT (zakup)" in wyjscie
    assert "NIE zasilony" not in wyjscie
    assert _liczba(spolka, "SELECT COUNT(*) FROM rejestr_vat_zakup") == 1


def test_rozrachunki_lista_dla_zapisu_z_bilansu_otwarcia_pokazuje_bilans_otwarcia(
    spolka: Path, capsys
) -> None:
    """Bilans otwarcia nie ma numeru w dzienniku: lista pisze „bilans otwarcia”, a nie „dekret None”."""
    conn = db.polacz(_baza(spolka))
    try:
        kontekst = kontekst_testowy("bilans otwarcia")
        konto = uslugi_ksiegi.konto_rozrachunkowe_kontrahenta(
            conn, kontekst=kontekst, nip=_NIP_ODBIORCY, obowiazuje_od=_START
        )
        okres_id = conn.execute("SELECT id FROM okres_obrotowy").fetchone()[0]
        dekret_id = uslugi_ksiegi.wprowadz_bilans_otwarcia(
            conn,
            kontekst=kontekst,
            okres_id=okres_id,
            pozycje=[
                uslugi_ksiegi.PozycjaBilansuOtwarcia(konto_numer=konto, strona="Wn", kwota=Decimal("1230.00")),
                uslugi_ksiegi.PozycjaBilansuOtwarcia(konto_numer="800", strona="Ma", kwota=Decimal("1230.00")),
            ],
        )
        zapis_id = conn.execute(
            "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?", (dekret_id, konto)
        ).fetchone()[0]
    finally:
        conn.close()
    assert main([
        "--config", str(spolka), "ksiegi", "rozrachunki", "otworz",
        "--zapis", str(zapis_id), "--termin", _TERMIN.isoformat(),
    ]) == 0
    capsys.readouterr()

    assert main(["--config", str(spolka), "ksiegi", "rozrachunki", "lista"]) == 0

    wyjscie = capsys.readouterr().out
    assert f"zapis {zapis_id}, bilans otwarcia, konto {konto}" in wyjscie
    assert "None" not in wyjscie
    assert "dekret" not in wyjscie.split("rozrachunek", 1)[1].split("\n", 1)[0]
