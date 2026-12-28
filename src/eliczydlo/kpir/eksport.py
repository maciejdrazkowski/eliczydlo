"""Eksporty deterministyczne tabel modułu `kpir` do `dane/eksport/` —
: "po każdej operacji zamknięcia [...] program zrzuca stan
do posortowanych plików tekstowych i to one wchodzą do gita".

Determinizm: ten sam stan bazy MUSI dać bajt w bajt ten sam plik —
jawne `ORDER BY` wszędzie (nigdy poleganie na kolejności zapisu),
`csv.writer(..., lineterminator="\\n")` (żeby wynik nie zależał od
platformy — domyślnie moduł `csv` pisze `\\r\\n`), brak jakiegokolwiek
timestampu GENERACJI w treści pliku."""

from __future__ import annotations

import io
import sqlite3
from pathlib import Path

from eliczydlo.core.pliki import pisarz_csv, zapisz_atomowo
from eliczydlo.kpir import kolumny
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku

_POLA_KPIR: tuple[str, ...] = (
    "lp",
    "data_zdarzenia",
    "kol3_nr_ksef",
    "kol4_nr_dowodu",
    "kol5_id_podatkowy_kraj",
    "kol6_nazwa",
    "kol7_adres",
    "kol8_opis",
    "kol9_wartosc_sprzedanych_towarow",
    "kol10_pozostale_przychody",
    "kol11_razem_przychod",
    "kol12_zakup_towarow",
    "kol13_koszty_uboczne_zakupu",
    "kol14_wynagrodzenia",
    "kol15_pozostale_wydatki",
    "kol16_razem_wydatki",
    "kol17_wolna",
    "kol18_koszty_br",
    "kol19_uwagi",
)


def _pusty_gdy_none(wartosc: object) -> object:
    return "" if wartosc is None else wartosc


def wiersze_ksiegi(conn: sqlite3.Connection, rok: int) -> list[tuple[str, list[object]]]:
    """Wpisy księgi `rok` posortowane po Lp.: para (okres księgowy
    „YYYY-MM”, komórki w kolejności 19 kolumn wzoru). Jedno zapytanie —
    z niego bierze i CSV, i wydruk PDF razem z sumami miesięcznymi."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT * FROM kpir_wpis WHERE rok = ? ORDER BY lp", (rok,)
    ).fetchall()
    return [
        (w["miesiac"], [_pusty_gdy_none(w[pole]) for pole in _POLA_KPIR])
        for w in wiersze
    ]


def komorki_ksiegi(conn: sqlite3.Connection, rok: int) -> list[list[object]]:
    """Komórki księgi `rok` w kolejności 19 kolumn wzoru, posortowane po
    Lp. — JEDNO źródło dla CSV (`eksportuj_kpir`) i wydruku PDF
    (`kpir.wydruk`), żeby oba pokazywały te same wiersze i te same
    wartości."""
    return [komorki for _, komorki in wiersze_ksiegi(conn, rok)]


def eksportuj_kpir(conn: sqlite3.Connection, rok: int, sciezka: Path) -> Path:
    """`kpir-{rok}.csv` — 19 kolumn wg wzoru Dz.U. 2025 poz. 1299,
    posortowane po Lp."""
    wiersze = komorki_ksiegi(conn, rok)

    sciezka.parent.mkdir(parents=True, exist_ok=True)
    bufor = io.StringIO(newline="")
    writer = pisarz_csv(bufor, lineterminator="\n")
    writer.writerow([k.nazwa for k in kolumny.KOLUMNY])
    for w in wiersze:
        writer.writerow(w)
    zapisz_atomowo(sciezka, bufor.getvalue().encode("utf-8"))
    return sciezka


def eksportuj_remanenty(conn: sqlite3.Connection, sciezka: Path) -> Path:
    conn.row_factory = sqlite3.Row
    # Spis miesięczny (tabela `remanent_miesieczny`) idzie obok rocznych, z typem `miesieczny`.
    wiersze = conn.execute(
        "SELECT rok, typ, data, wartosc, sciezka_dokumentu FROM remanent "
        "UNION ALL SELECT CAST(substr(miesiac, 1, 4) AS INTEGER), 'miesieczny', data, wartosc, NULL "
        "FROM remanent_miesieczny ORDER BY rok, typ"
    ).fetchall()

    sciezka.parent.mkdir(parents=True, exist_ok=True)
    bufor = io.StringIO(newline="")
    writer = pisarz_csv(bufor, lineterminator="\n")
    writer.writerow(["rok", "typ", "data", "wartosc", "sciezka_dokumentu"])
    for w in wiersze:
        writer.writerow(
            [w["rok"], w["typ"], w["data"], w["wartosc"], _pusty_gdy_none(w["sciezka_dokumentu"])]
        )
    zapisz_atomowo(sciezka, bufor.getvalue().encode("utf-8"))
    return sciezka


def eksportuj_srodki_trwale(conn: sqlite3.Connection, sciezka: Path) -> Path:
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        """
        SELECT id, nazwa, kst, data_przyjecia, wartosc_poczatkowa, stawka_amortyzacji_roczna,
               data_zbycia, przyczyna_zbycia, dokument_zbycia
        FROM srodek_trwaly ORDER BY id
        """
    ).fetchall()

    sciezka.parent.mkdir(parents=True, exist_ok=True)
    bufor = io.StringIO(newline="")
    writer = pisarz_csv(bufor, lineterminator="\n")
    # Trzy kolumny zbycia (migracja 0024) są w eksporcie audytowym, bo
    # bez nich składnik sprzedany wygląda w CSV dokładnie jak składnik
    # nadal w firmie — a to CSV jest śladem w historii repozytorium.
    writer.writerow(
        [
            "id", "nazwa", "kst", "data_przyjecia", "wartosc_poczatkowa",
            "stawka_amortyzacji_roczna", "data_zbycia", "przyczyna_zbycia",
            "dokument_zbycia",
        ]
    )
    for w in wiersze:
        writer.writerow(
            [
                w["id"], w["nazwa"], w["kst"], w["data_przyjecia"],
                w["wartosc_poczatkowa"], w["stawka_amortyzacji_roczna"],
                _pusty_gdy_none(w["data_zbycia"]),
                _pusty_gdy_none(w["przyczyna_zbycia"]),
                _pusty_gdy_none(w["dokument_zbycia"]),
            ]
        )
    zapisz_atomowo(sciezka, bufor.getvalue().encode("utf-8"))
    return sciezka


def eksportuj_zamkniecia(conn: sqlite3.Connection, sciezka: Path) -> Path:
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        """
        SELECT okres, zamknieto_ts, suma_kontrolna_kpir, zaliczka_pit, skladka_zdrowotna
        FROM zamkniecie_miesiaca ORDER BY okres
        """
    ).fetchall()

    sciezka.parent.mkdir(parents=True, exist_ok=True)
    bufor = io.StringIO(newline="")
    writer = pisarz_csv(bufor, lineterminator="\n")
    writer.writerow(
        ["okres", "zamknieto_ts", "suma_kontrolna_kpir", "zaliczka_pit", "skladka_zdrowotna"]
    )
    for w in wiersze:
        writer.writerow(
            [
                w["okres"],
                w["zamknieto_ts"],
                _pusty_gdy_none(w["suma_kontrolna_kpir"]),
                _pusty_gdy_none(w["zaliczka_pit"]),
                _pusty_gdy_none(w["skladka_zdrowotna"]),
            ]
        )
    zapisz_atomowo(sciezka, bufor.getvalue().encode("utf-8"))
    return sciezka


def eksportuj_wszystko(conn: sqlite3.Connection, katalog_eksport: Path, rok: int) -> list[Path]:
    """Zbiorcze wywołanie wszystkich eksportów modułu `kpir` — wołane po
    każdej operacji zapisu/zamknięcia z CLI."""
    return [
        eksportuj_kpir(conn, rok, katalog_eksport / f"kpir-{rok}.csv"),
        eksportuj_remanenty(conn, katalog_eksport / "remanenty.csv"),
        eksportuj_srodki_trwale(conn, katalog_eksport / "srodki-trwale.csv"),
        eksportuj_zamkniecia(conn, katalog_eksport / "zamkniecia.csv"),
        kpir_zamkniecie_roku.eksportuj_zamkniecie_roku(
            conn, katalog_eksport / "zamkniecia-roczne.csv"
        ),
    ]
