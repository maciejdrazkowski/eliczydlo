"""Niezmienniczość Wn = Ma, niezmienność zatwierdzonego zapisu i storno
czerwone — kryterium odbioru.

Kryterium brzmi: dekret niezbilansowany jest ODMÓWIONY PRZED ZAPISEM, na
dwóch poziomach niezależnie (kod i wyzwalacz), a test dowodzi obu. Stąd
podział tego pliku:

* część 1 — poziom KODU: `ksiegi.dziennik` liczy obie strony w `Decimal`
  i odmawia, zanim cokolwiek dotknie bazy. Dowodem jest nie tylko
  wyjątek, ale i to, że po odmowie w bazie NIE MA ani dekretu roboczego,
  ani zapisu;
* część 2 — poziom SCHEMATU: ten sam dekret wstawiony ręcznym SQL-em, z
  pominięciem całego kodu Pythona, odbija się od wyzwalacza. Ta część
  jest tym, co odróżnia blokadę od uprzejmej prośby;
* część 3 — niezmienność zatwierdzonego zapisu;
* część 4 — storno CZERWONE przechodzi, a storno CZARNE nie istnieje
  jako ścieżka.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.ksiegi import dziennik, model, plan_kont, osoba
from eliczydlo.ksiegi.dziennik import PozycjaDekretu

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_OPERACJA = date(2027, 3, 1)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "ksiegi.db")
    db.migruj(polaczenie)
    plan_kont.zasiej_plan_kont(polaczenie, obowiazuje_od=_START)
    model.otworz_okres(polaczenie, nazwa="2027", data_od=_START, data_do=_KONIEC)
    osoba.ustal(polaczenie, nazwa="Anna Testowa", od=_START)
    yield polaczenie
    polaczenie.close()


def _sprzedaz() -> list[PozycjaDekretu]:
    """Faktura sprzedaży 1000 netto + 230 VAT: trzy pozycje, dwie strony."""
    return [
        PozycjaDekretu("200", "Wn", Decimal("1230.00")),
        PozycjaDekretu("700", "Ma", Decimal("1000.00")),
        PozycjaDekretu("221", "Ma", Decimal("230.00")),
    ]


def _ile(conn: sqlite3.Connection, tabela: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0])


# =====================================================================
# 1. Poziom KODU — odmowa przed zapisem
# =====================================================================


def test_dekret_zbilansowany_przechodzi(conn: sqlite3.Connection):
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="FV 1/2027",
        pozycje=_sprzedaz(),
    )
    wiersz = dziennik.dekret(conn, dekret_id)
    assert wiersz is not None
    assert wiersz["status"] == "zatwierdzony"
    assert wiersz["zatwierdzono_ts"]
    assert len(dziennik.zapisy(conn, dekret_id)) == 3


def test_dekret_niezbilansowany_jest_odmowiony_a_nie_zapisany(conn: sqlite3.Connection):
    """Rdzeń kryterium odbioru: odmowa, nie zapisany-i-zgłoszony."""
    with pytest.raises(KsiegiError) as blad:
        dziennik.zaksieguj(
            conn,
            data_operacji=_OPERACJA,
            data_zaksiegowania=_OPERACJA,
            opis="FV 2/2027",
            pozycje=[
                PozycjaDekretu("200", "Wn", Decimal("1230.00")),
                PozycjaDekretu("700", "Ma", Decimal("1000.00")),
            ],
        )
    assert blad.value.kod == "ksiegi.dekret_niezbilansowany"
    assert "230" in str(blad.value)
    assert _ile(conn, "dekret") == 0, "po odmowie nie ma prawa zostać nawet dekret roboczy"
    assert _ile(conn, "zapis") == 0


def test_pusty_dekret_nie_da_sie_zatwierdzic(conn: sqlite3.Connection):
    with pytest.raises(KsiegiError) as exc:
        dziennik.zaksieguj(
            conn,
            data_operacji=_OPERACJA,
            data_zaksiegowania=_OPERACJA,
            opis="pusty",
            pozycje=[],
        )
    assert exc.value.kod == "ksiegi.dekret_pusty"
    assert _ile(conn, "dekret") == 0


def test_dekret_roboczy_wolno_miec_niezbilansowany(conn: sqlite3.Connection):
    """Roboczy jest po to, żeby dało się go dopiero składać. Odmowa pada
    dopiero przy zatwierdzeniu."""
    dekret_id = dziennik.utworz_dekret_roboczy(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="w budowie",
        pozycje=[PozycjaDekretu("200", "Wn", Decimal("1230.00"))],
    )
    wiersz = dziennik.dekret(conn, dekret_id)
    assert wiersz is not None and wiersz["status"] == "roboczy"
    with pytest.raises(KsiegiError) as exc:
        dziennik.zatwierdz_dekret(conn, dekret_id)
    assert exc.value.kod == "ksiegi.dekret_niezbilansowany"
    wiersz = dziennik.dekret(conn, dekret_id)
    assert wiersz is not None and wiersz["status"] == "roboczy"


def test_suma_liczona_jest_ze_znakiem_a_nie_z_wartosci_bezwzglednych(
    conn: sqlite3.Connection,
):
    """Storno czerwone po ZŁEJ stronie ma zostać odrzucone.

    Wn: 1230 i −1230 (razem 0). Ma: 1230. Na sumach wartości
    bezwzględnych obie strony dałyby 2460 i dekret by przeszedł."""
    with pytest.raises(KsiegiError) as exc:
        dziennik.zaksieguj(
            conn,
            data_operacji=_OPERACJA,
            data_zaksiegowania=_OPERACJA,
            opis="storno po złej stronie",
            pozycje=[
                PozycjaDekretu("200", "Wn", Decimal("1230.00")),
                PozycjaDekretu("200", "Wn", Decimal("-1230.00")),
                PozycjaDekretu("700", "Ma", Decimal("1230.00")),
            ],
        )
    assert exc.value.kod == "ksiegi.dekret_niezbilansowany"


def test_kwota_drobniejsza_niz_grosz_jest_odmowiona(conn: sqlite3.Connection):
    """Zaokrąglenie kwoty pojedynczego zapisu potrafi rozbić Wn = Ma —
    program odmawia zamiast wstawiać wartość zastępczą."""
    with pytest.raises(NieprawidloweDaneError) as exc:
        dziennik.zaksieguj(
            conn,
            data_operacji=_OPERACJA,
            data_zaksiegowania=_OPERACJA,
            opis="ułamek grosza",
            pozycje=[
                PozycjaDekretu("200", "Wn", Decimal("10.005")),
                PozycjaDekretu("700", "Ma", Decimal("10.005")),
            ],
        )
    assert exc.value.kod == "kwota_poza_groszem"
    assert _ile(conn, "dekret") == 0


def test_zapis_na_zero_odmawia_z_kodem_i_bez_dekretu(conn: sqlite3.Connection):
    """Kwota 0,00 bilansuje się sama ze sobą (0 = 0), więc bez osobnej odmowy dochodziła do bazy i wracała
    surowym `sqlite3.IntegrityError`."""
    with pytest.raises(KsiegiError) as exc:
        dziennik.zaksieguj(
            conn,
            data_operacji=_OPERACJA,
            data_zaksiegowania=_OPERACJA,
            opis="zapis na zero",
            pozycje=[
                PozycjaDekretu("130", "Wn", Decimal("0")),
                PozycjaDekretu("800", "Ma", Decimal("0")),
            ],
        )
    assert exc.value.kod == "ksiegi.zapis_zerowy"
    assert "130" in str(exc.value)
    assert _ile(conn, "dekret") == 0


def test_kwoty_wracaja_z_bazy_bez_straty_cyfr(conn: sqlite3.Connection):
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="FV 1/2027",
        pozycje=_sprzedaz(),
    )
    kwoty = [p.kwota for p in dziennik.pozycje_dekretu(conn, dekret_id)]
    assert kwoty == [Decimal("1230.00"), Decimal("1000.00"), Decimal("230.00")]


def test_ksiegowanie_poza_okresem_odmawia(conn: sqlite3.Connection):
    with pytest.raises(KsiegiError) as exc:
        dziennik.zaksieguj(
            conn,
            data_operacji=date(2029, 1, 5),
            data_zaksiegowania=date(2029, 1, 5),
            opis="poza okresem",
            pozycje=_sprzedaz(),
        )
    assert exc.value.kod == "ksiegi.okres_nieznany"


def test_ksiegowanie_na_nieznane_konto_odmawia(conn: sqlite3.Connection):
    with pytest.raises(KsiegiError) as exc:
        dziennik.zaksieguj(
            conn,
            data_operacji=_OPERACJA,
            data_zaksiegowania=_OPERACJA,
            opis="konto z powietrza",
            pozycje=[
                PozycjaDekretu("999", "Wn", Decimal("10.00")),
                PozycjaDekretu("700", "Ma", Decimal("10.00")),
            ],
        )
    assert exc.value.kod == "ksiegi.konto_nieznane"
    assert _ile(conn, "dekret") == 0


# =====================================================================
# 2. Poziom SCHEMATU — ten sam dekret ręcznym SQL-em
# =====================================================================


def _recznie_dekret_z_zapisami(
    conn: sqlite3.Connection, pozycje: list[tuple[str, str, int]]
) -> int:
    """Dekret roboczy z zapisami wstawiony WYŁĄCZNIE SQL-em, z pominięciem
    `ksiegi.dziennik` — tak jak zrobiłby to ręczny `sqlite3` albo kod
    dopisany za rok przez kogoś, kto o tej warstwie nie wie."""
    cur = conn.execute(
        "INSERT INTO dekret (okres_id, numer, data_operacji, data_zaksiegowania, opis,"
        " osoba_odpowiedzialna)"
        " VALUES (1, 999, '2027-03-01', '2027-03-01', 'ręcznie', 'Anna Testowa')"
    )
    dekret_id = int(cur.lastrowid or 0)
    for lp, (konto_numer, strona, grosze) in enumerate(pozycje, start=1):
        conn.execute(
            "INSERT INTO zapis (dekret_id, lp, konto_numer, strona, kwota_grosze)"
            " VALUES (?, ?, ?, ?, ?)",
            (dekret_id, lp, konto_numer, strona, grosze),
        )
    return dekret_id


def test_wyzwalacz_odmawia_zatwierdzenia_niezbilansowanego(conn: sqlite3.Connection):
    """Drugi poziom, niezależny od kodu Pythona."""
    dekret_id = _recznie_dekret_z_zapisami(
        conn, [("200", "Wn", 123000), ("700", "Ma", 100000)]
    )
    with pytest.raises(sqlite3.IntegrityError, match="niezbilansowany"):
        conn.execute(
            "UPDATE dekret SET status = 'zatwierdzony', zatwierdzono_ts = 'x' WHERE id = ?",
            (dekret_id,),
        )
    wiersz = dziennik.dekret(conn, dekret_id)
    assert wiersz is not None and wiersz["status"] == "roboczy"


def test_wyzwalacz_odmawia_zatwierdzenia_pustego_dekretu(conn: sqlite3.Connection):
    """Pusty dekret sumuje się do zera i przeszedłby przez wyzwalacz
    bilansu — dlatego odmowa jest osobna."""
    dekret_id = _recznie_dekret_z_zapisami(conn, [])
    with pytest.raises(sqlite3.IntegrityError, match="ani jednego zapisu"):
        conn.execute(
            "UPDATE dekret SET status = 'zatwierdzony', zatwierdzono_ts = 'x' WHERE id = ?",
            (dekret_id,),
        )


def test_wyzwalacz_przepuszcza_zbilansowany_ze_stornem(conn: sqlite3.Connection):
    """Kwoty ujemne mają przechodzić — `CHECK (kwota_grosze > 0)` byłby
    tu błędem."""
    dekret_id = _recznie_dekret_z_zapisami(
        conn,
        [("200", "Wn", 123000), ("200", "Wn", -23000), ("700", "Ma", 100000)],
    )
    conn.execute(
        "UPDATE dekret SET status = 'zatwierdzony', zatwierdzono_ts = 'x' WHERE id = ?",
        (dekret_id,),
    )
    wiersz = dziennik.dekret(conn, dekret_id)
    assert wiersz is not None and wiersz["status"] == "zatwierdzony"


def test_zapis_na_zero_odmawia(conn: sqlite3.Connection):
    dekret_id = _recznie_dekret_z_zapisami(conn, [])
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO zapis (dekret_id, lp, konto_numer, strona, kwota_grosze)"
            " VALUES (?, 1, '200', 'Wn', 0)",
            (dekret_id,),
        )


def test_strona_spoza_wn_ma_odmawia(conn: sqlite3.Connection):
    dekret_id = _recznie_dekret_z_zapisami(conn, [])
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO zapis (dekret_id, lp, konto_numer, strona, kwota_grosze)"
            " VALUES (?, 1, '200', 'WN', 100)",
            (dekret_id,),
        )


# =====================================================================
# 3. Niezmienność zatwierdzonego zapisu
# =====================================================================


@pytest.fixture
def zatwierdzony(conn: sqlite3.Connection) -> tuple[sqlite3.Connection, int]:
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="FV 1/2027",
        pozycje=_sprzedaz(),
    )
    return conn, dekret_id


def test_zatwierdzonego_zapisu_nie_da_sie_zmienic(
    zatwierdzony: tuple[sqlite3.Connection, int],
):
    conn, dekret_id = zatwierdzony
    with pytest.raises(sqlite3.IntegrityError, match="nie wolno zmienić"):
        conn.execute(
            "UPDATE zapis SET kwota_grosze = 1 WHERE dekret_id = ?", (dekret_id,)
        )


def test_zatwierdzonego_zapisu_nie_da_sie_usunac(
    zatwierdzony: tuple[sqlite3.Connection, int],
):
    conn, dekret_id = zatwierdzony
    with pytest.raises(sqlite3.IntegrityError, match="nie wolno usunąć"):
        conn.execute("DELETE FROM zapis WHERE dekret_id = ?", (dekret_id,))


def test_do_zatwierdzonego_dekretu_nie_da_sie_dopisac_zapisu(
    zatwierdzony: tuple[sqlite3.Connection, int],
):
    conn, dekret_id = zatwierdzony
    with pytest.raises(sqlite3.IntegrityError, match="nie wolno dopisać"):
        conn.execute(
            "INSERT INTO zapis (dekret_id, lp, konto_numer, strona, kwota_grosze)"
            " VALUES (?, 9, '100', 'Wn', 100)",
            (dekret_id,),
        )


def test_zatwierdzonego_dekretu_nie_da_sie_zmienic_ani_usunac(
    zatwierdzony: tuple[sqlite3.Connection, int],
):
    conn, dekret_id = zatwierdzony
    with pytest.raises(sqlite3.IntegrityError, match="nie wolno zmienić"):
        conn.execute("UPDATE dekret SET opis = 'inny' WHERE id = ?", (dekret_id,))
    with pytest.raises(sqlite3.IntegrityError, match="nie wolno usunąć"):
        conn.execute("DELETE FROM dekret WHERE id = ?", (dekret_id,))


def test_zatwierdzenie_drugi_raz_odmawia(
    zatwierdzony: tuple[sqlite3.Connection, int],
):
    conn, dekret_id = zatwierdzony
    with pytest.raises(KsiegiError) as exc:
        dziennik.zatwierdz_dekret(conn, dekret_id)
    assert exc.value.kod == "ksiegi.dekret_juz_zatwierdzony"


# =====================================================================
# 4. Storno — czerwone przechodzi, czarnego nie ma jako ścieżki
# =====================================================================


def test_storno_czerwone_zdejmuje_kwoty_po_tych_samych_stronach(
    zatwierdzony: tuple[sqlite3.Connection, int],
):
    conn, dekret_id = zatwierdzony
    pierwotne = dziennik.pozycje_dekretu(conn, dekret_id)

    storno_id = dziennik.stornuj_czerwonym(
        conn,
        dekret_id=dekret_id,
        data_zaksiegowania=date(2027, 4, 1),
        opis="storno FV 1/2027",
    )
    stornujace = dziennik.pozycje_dekretu(conn, storno_id)

    assert [p.strona for p in stornujace] == [p.strona for p in pierwotne], (
        "storno CZERWONE stoi po TEJ SAMEJ stronie — zamiana stron to storno "
        "czarne, którego nie dopuszcza"
    )
    assert [p.kwota for p in stornujace] == [-p.kwota for p in pierwotne]

    wiersz_storna = dziennik.dekret(conn, storno_id)
    assert wiersz_storna is not None
    assert wiersz_storna["status"] == "zatwierdzony"
    assert wiersz_storna["storno_do_dekretu_id"] == dekret_id
    assert wiersz_storna["data_operacji"] == _OPERACJA.isoformat(), (
        "korekta dotyczy tej samej operacji gospodarczej, więc dziedziczy jej datę"
    )

    wiersz_pierwotny = dziennik.dekret(conn, dekret_id)
    assert wiersz_pierwotny is not None
    assert wiersz_pierwotny["status"] == "stornowany"
    assert wiersz_pierwotny["opis"] == "FV 1/2027", "treść pierwotna zostaje nietknięta"


def test_storno_nie_podbija_obrotow(zatwierdzony: tuple[sqlite3.Connection, int]):
    """Cały powód decyzji zmierzony na obrotach konta 200.

    Storno czarne (zapis odwrotny po stronie przeciwnej) dałoby obroty Wn
    1230 i obroty Ma 1230 — czyli 2460 obrotu z operacji, której nie
    było. Czerwone zostawia obrót Wn równy zeru."""
    conn, dekret_id = zatwierdzony
    dziennik.stornuj_czerwonym(
        conn,
        dekret_id=dekret_id,
        data_zaksiegowania=date(2027, 4, 1),
        opis="storno FV 1/2027",
    )
    obroty = conn.execute(
        "SELECT strona, SUM(kwota_grosze) AS suma FROM zapis"
        " WHERE konto_numer = '200' GROUP BY strona"
    ).fetchall()
    assert [(w["strona"], w["suma"]) for w in obroty] == [("Wn", 0)]


def test_storna_dekretu_roboczego_nie_ma(conn: sqlite3.Connection):
    dekret_id = dziennik.utworz_dekret_roboczy(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="roboczy",
        pozycje=_sprzedaz(),
    )
    with pytest.raises(KsiegiError) as exc:
        dziennik.stornuj_czerwonym(
            conn,
            dekret_id=dekret_id,
            data_zaksiegowania=date(2027, 4, 1),
            opis="storno robocze",
        )
    assert exc.value.kod == "ksiegi.dekret_nie_zatwierdzony"


def test_drugie_storno_tego_samego_dekretu_odmawia(
    zatwierdzony: tuple[sqlite3.Connection, int],
):
    conn, dekret_id = zatwierdzony
    dziennik.stornuj_czerwonym(
        conn, dekret_id=dekret_id, data_zaksiegowania=date(2027, 4, 1), opis="storno"
    )
    with pytest.raises(KsiegiError) as exc:
        dziennik.stornuj_czerwonym(
            conn,
            dekret_id=dekret_id,
            data_zaksiegowania=date(2027, 4, 2),
            opis="storno drugie",
        )
    assert exc.value.kod == "ksiegi.dekret_juz_stornowany"


def test_storno_storna_odmawia_i_nie_przywraca_kwot(
    zatwierdzony: tuple[sqlite3.Connection, int],
):
    """Faktura 1230 zł: dekret 200 Wn 1230, storno 200 Wn -1230 (saldo 0). Storno tego storna dałoby
    200 Wn +1230, czyli obrót Wn 1230 z operacji, której nie ma. Odmowa, obroty zostają zerowe."""
    conn, dekret_id = zatwierdzony
    storno_id = dziennik.stornuj_czerwonym(
        conn, dekret_id=dekret_id, data_zaksiegowania=date(2027, 4, 1), opis="storno FV 1/2027"
    )
    with pytest.raises(KsiegiError) as exc:
        dziennik.stornuj_czerwonym(
            conn, dekret_id=storno_id, data_zaksiegowania=date(2027, 4, 2), opis="storno storna"
        )
    assert exc.value.kod == "ksiegi.storno_storna"

    obroty = conn.execute(
        "SELECT strona, SUM(kwota_grosze) AS suma FROM zapis"
        " WHERE konto_numer = '200' GROUP BY strona"
    ).fetchall()
    assert [(w["strona"], w["suma"]) for w in obroty] == [("Wn", 0)]
    assert dziennik.dekret(conn, storno_id)["status"] == "zatwierdzony"
    assert dziennik.dekret(conn, dekret_id)["status"] == "stornowany"


def test_storno_czarne_nie_istnieje_jako_sciezka():
    """Decyzja nie jest tu ustawieniem ani ostrzeżeniem w komentarzu —
    w module NIE MA funkcji, która wytworzyłaby zapis odwrotny po stronie
    przeciwnej. Ten test jest zapadką: gdyby ktoś taką funkcję dopisał,
    ma się o niego odbić razem z decyzją, a nie po cichu obok niej."""
    publiczne = {n for n in dir(dziennik) if not n.startswith("_")}
    assert "stornuj_czerwonym" in publiczne
    assert not [n for n in publiczne if "czarn" in n.lower() or "odwrotn" in n.lower()]


# =====================================================================
# 5. Numer w dzienniku: liczony w jednym przebiegu, nie po całym okresie na każdy wiersz
# =====================================================================


def _licznik_krokow(conn: sqlite3.Connection, wywolanie) -> int:
    """Ile razy SQLite wywołał postęp w czasie `wywolanie`. Postęp idzie co 1000 instrukcji maszyny, więc liczba
    rośnie z pracą zapytania, a nie z czasem zegara."""
    kroki = 0

    def licznik() -> int:
        nonlocal kroki
        kroki += 1
        return 0

    conn.set_progress_handler(licznik, 1000)
    try:
        wywolanie()
    finally:
        conn.set_progress_handler(None, 0)
    return kroki


def _zaksieguj_n_dekretow(conn: sqlite3.Connection, n: int, dzien: date) -> None:
    for i in range(n):
        dziennik.zaksieguj(
            conn,
            data_operacji=dzien,
            data_zaksiegowania=dzien,
            opis=f"zapis {i + 1}",
            pozycje=[
                PozycjaDekretu("200", "Wn", Decimal("1.00")),
                PozycjaDekretu("700", "Ma", Decimal("1.00")),
            ],
        )


def test_numer_w_dzienniku_nie_rosnie_kwadratowo_z_liczba_dekretow(conn: sqlite3.Connection):
    """Liczenie numeru przez skorelowany COUNT po całym okresie daje koszt rzędu n^2: dla 2000 dekretów około
    czterokrotność kosztu dla 1000. Numeracja w jednym przebiegu (ROW_NUMBER) daje koszt zbliżony do liniowego,
    więc stosunek musi zostać poniżej 3.

    Dane: wszystkie dekrety tej samej daty zaksięgowania, więc porządek dziennika to numer dekretu i dekret k-ty
    ma nr k. Okres ma 1000 dekretów, potem jeszcze 1000 (łącznie 2000). Każdy pomiar to jedno wywołanie
    `dekrety_okresu`."""
    dzien = date(2027, 3, 1)
    okres_id = int(conn.execute("SELECT id FROM okres_obrotowy").fetchone()[0])
    _zaksieguj_n_dekretow(conn, 1000, dzien)
    kroki_1000 = _licznik_krokow(conn, lambda: dziennik.dekrety_okresu(conn, okres_id))
    _zaksieguj_n_dekretow(conn, 1000, dzien)
    kroki_2000 = _licznik_krokow(conn, lambda: dziennik.dekrety_okresu(conn, okres_id))

    assert kroki_2000 < 3 * kroki_1000, (kroki_1000, kroki_2000)
    numery = [w["nr_w_dzienniku"] for w in dziennik.dekrety_okresu(conn, okres_id)]
    assert numery == list(range(1, 2001))


def test_numer_w_dzienniku_idzie_po_dacie_zaksiegowania_a_nie_po_numerze(conn: sqlite3.Connection):
    """Numer z dziennika to kolejność chronologiczna: data zaksięgowania, potem numer dekretu. Ręcznie:
    dekret 1 (numer 1) zaksięgowany 10.01, dekret 2 (numer 2) zaksięgowany 05.01, dekret 3 roboczy (numer 3),
    dekret 4 bilans otwarcia (numer 4), dekret 5 zaksięgowany 10.01 (numer 5).
    Wejście do dziennika: 05.01 to dekret 2, potem 10.01 z numerem 1 i z numerem 5. Stąd nr: 2 -> 1, 1 -> 2,
    5 -> 3. Dekret roboczy i bilans otwarcia nie wchodzą, więc dostają None."""
    okres_id = int(conn.execute("SELECT id FROM okres_obrotowy").fetchone()[0])
    pozycje = [
        PozycjaDekretu("200", "Wn", Decimal("10.00")),
        PozycjaDekretu("700", "Ma", Decimal("10.00")),
    ]
    d1 = dziennik.zaksieguj(
        conn, data_operacji=date(2027, 1, 10), data_zaksiegowania=date(2027, 1, 10), opis="d1", pozycje=pozycje
    )
    d2 = dziennik.zaksieguj(
        conn, data_operacji=date(2027, 1, 5), data_zaksiegowania=date(2027, 1, 5), opis="d2", pozycje=pozycje
    )
    d3 = dziennik.utworz_dekret_roboczy(
        conn, data_operacji=date(2027, 1, 20), data_zaksiegowania=date(2027, 1, 20), opis="d3", pozycje=pozycje
    )
    d4 = dziennik.zaksieguj(
        conn,
        data_operacji=_START,
        data_zaksiegowania=_START,
        opis="bilans",
        pozycje=pozycje,
        rodzaj="bilans_otwarcia",
    )
    d5 = dziennik.zaksieguj(
        conn, data_operacji=date(2027, 1, 10), data_zaksiegowania=date(2027, 1, 10), opis="d5", pozycje=pozycje
    )

    nr = {w["id"]: w["nr_w_dzienniku"] for w in dziennik.dekrety_okresu(conn, okres_id)}
    assert nr[d2] == 1
    assert nr[d1] == 2
    assert nr[d5] == 3
    assert nr[d3] is None
    assert nr[d4] is None


def test_liczba_zapytan_odczytu_dziennika_nie_rosnie_z_liczba_dekretow(conn: sqlite3.Connection):
    """Odczyt dziennika dla 10 i 200 dekretów wykonuje tyle samo zapytań SQL, a numery idą bez luk od 1.
    Test pilnuje kształtu: numer z dziennika nie wraca jako osobne zapytanie na każdy dekret i żaden ślad nie zawiera
    podzapytania `nr_k`. Koszt mierzy test z progress handlerem powyżej. Ręcznie: 10 dekretów i 200 dekretów."""
    okres_id = int(conn.execute("SELECT id FROM okres_obrotowy").fetchone()[0])
    dzien = date(2027, 3, 1)

    def zapytania_odczytu() -> list[str]:
        slad: list[str] = []
        conn.set_trace_callback(slad.append)
        try:
            dziennik.dekrety_okresu(conn, okres_id)
        finally:
            conn.set_trace_callback(None)
        return slad

    _zaksieguj_n_dekretow(conn, 10, dzien)
    dla_10 = zapytania_odczytu()
    _zaksieguj_n_dekretow(conn, 190, dzien)
    dla_200 = zapytania_odczytu()

    assert len(dla_10) == len(dla_200)
    assert not [z for z in dla_200 if "nr_k" in z]
    numery = [w["nr_w_dzienniku"] for w in dziennik.dekrety_okresu(conn, okres_id)]
    assert numery == list(range(1, 201))
