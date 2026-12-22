"""Migracja 0360 a wspólnik zapisany przed tabelami `wspolnik_tytul_skladek` i `wspolnik_zgloszenie`.

Tytuł składek z kolumny `okres_wspolnika.tytul_skladek` przechodzi na miesiąc początku okresu. Zgłoszenie ZUA, ZZA
albo ZWUA przygotowane przed migracją ma tylko ślad w `dziennik_zdarzen`: migracja odtwarza z niego wiersz przy okresie,
do którego pasuje data w nazwie pliku (z kodem tytułu albo bez), więc blokada poprawki okresu widzi także stare
zgłoszenia.

Liczby policzone ręcznie: okres 1.01.2027 do 28.02.2027 (wykreślenie) ma ZUA za 1.01.2027 i ZWUA za 1.03.2027, czyli
dzień po wykreśleniu. Okres od 1.05.2027 trwa i nie ma zgłoszenia. Plik ZUA właściciela z tą samą datą, co wpis
wspólnika, nie należy do okresu wspólnika, a ZUA za 1.04.2027 nie pasuje do żadnego okresu.
"""

from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

from eliczydlo.core import db
from eliczydlo.podatki import wspolnik as podatki_wspolnik

_NIP = "1122003017"


def _migracje_przed_0360(tmp_path: Path) -> Path:
    katalog = tmp_path / "migracje_przed_0360"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem[:4] < "0360":
            shutil.copy(plik, katalog / plik.name)
    return katalog


def _zdarzenie_zus(conn, plik: str) -> None:
    conn.execute(
        "INSERT INTO dziennik_zdarzen (operacja, encja, dane_po) VALUES ('zgloszenie_zus_zapisane', 'zgloszenie_zus', ?)",
        (json.dumps({"plik": plik}),),
    )


def test_migracja_0360_rozpoznaje_nazwy_z_kodem_tytulu_i_zza(tmp_path: Path):
    """Nazwa `<rodzaj>-wspolnik-<data>-054300.xml`: ZZA i ZWUA okresu zamkniętego (wykreślenie 28.02.2027, więc ZWUA
    za 1.03.2027) oraz ZUA okresu od 1.05.2027. Plik właściciela z tą samą datą i ZUA za 1.04.2027 nie należą do
    żadnego okresu."""
    polaczenie = db.polacz(tmp_path / "stara.db")
    try:
        db.migruj(polaczenie, katalog=_migracje_przed_0360(tmp_path))
        polaczenie.execute("PRAGMA foreign_keys = OFF")
        zamkniety = polaczenie.execute(
            "INSERT INTO okres_wspolnika (ubezpieczony_id, obowiazuje_od, obowiazuje_do, tytul_skladek) "
            "VALUES (1, '2027-01-01', '2027-02-28', 'jdg')"
        ).lastrowid
        otwarty = polaczenie.execute(
            "INSERT INTO okres_wspolnika (ubezpieczony_id, obowiazuje_od, obowiazuje_do, tytul_skladek) "
            "VALUES (1, '2027-05-01', NULL, 'wspolnik')"
        ).lastrowid
        _zdarzenie_zus(polaczenie, "ZZA-wspolnik-2027-01-01-054300.xml")
        _zdarzenie_zus(polaczenie, "ZWUA-wspolnik-2027-03-01-054300.xml")
        _zdarzenie_zus(polaczenie, "ZUA-wspolnik-2027-05-01-054300.xml")
        _zdarzenie_zus(polaczenie, "ZUA-wlasciciel-2027-01-01-051000.xml")
        _zdarzenie_zus(polaczenie, "ZUA-wspolnik-2027-04-01-054300.xml")
        polaczenie.commit()

        db.migruj(polaczenie)

        zgloszenia = polaczenie.execute(
            "SELECT okres_id, rodzaj, sciezka FROM wspolnik_zgloszenie ORDER BY okres_id, rodzaj"
        ).fetchall()
        assert zgloszenia == [
            (zamkniety, "ZWUA", "ZWUA-wspolnik-2027-03-01-054300.xml"),
            (zamkniety, "ZZA", "ZZA-wspolnik-2027-01-01-054300.xml"),
            (otwarty, "ZUA", "ZUA-wspolnik-2027-05-01-054300.xml"),
        ]
    finally:
        polaczenie.close()


def test_migracja_0360_odtwarza_zgloszenia_z_dziennika_i_przenosi_tytul(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "stara.db")
    try:
        db.migruj(polaczenie, katalog=_migracje_przed_0360(tmp_path))
        polaczenie.execute("PRAGMA foreign_keys = OFF")
        polaczenie.execute(
            "INSERT OR REPLACE INTO podmiot (id, entity_id, nazwa) VALUES (1, ?, 'Testowa')", (_NIP,)
        )
        zamkniety = polaczenie.execute(
            "INSERT INTO okres_wspolnika (ubezpieczony_id, obowiazuje_od, obowiazuje_do, tytul_skladek) "
            "VALUES (1, '2027-01-01', '2027-02-28', 'jdg')"
        ).lastrowid
        otwarty = polaczenie.execute(
            "INSERT INTO okres_wspolnika (ubezpieczony_id, obowiazuje_od, obowiazuje_do, tytul_skladek) "
            "VALUES (1, '2027-05-01', NULL, 'wspolnik')"
        ).lastrowid
        _zdarzenie_zus(polaczenie, "ZUA-wspolnik-2027-01-01.xml")
        _zdarzenie_zus(polaczenie, "ZWUA-wspolnik-2027-03-01.xml")
        _zdarzenie_zus(polaczenie, "ZUA-wlasciciel-2027-01-01.xml")
        _zdarzenie_zus(polaczenie, "ZUA-wspolnik-2027-04-01.xml")
        polaczenie.commit()

        db.migruj(polaczenie)

        assert "0360_wspolnik_tytul_od_miesiaca_i_wynagrodzenie_reczne" in db.zastosowane_migracje(polaczenie)
        zgloszenia = polaczenie.execute(
            "SELECT okres_id, rodzaj, sciezka, entity_id FROM wspolnik_zgloszenie ORDER BY okres_id, rodzaj"
        ).fetchall()
        assert zgloszenia == [
            (zamkniety, "ZUA", "ZUA-wspolnik-2027-01-01.xml", _NIP),
            (zamkniety, "ZWUA", "ZWUA-wspolnik-2027-03-01.xml", _NIP),
        ]
        tytuly = polaczenie.execute(
            "SELECT okres_id, od_miesiaca, tytul_skladek, entity_id FROM wspolnik_tytul_skladek ORDER BY okres_id"
        ).fetchall()
        assert tytuly == [
            (zamkniety, "2027-01-01", "jdg", _NIP),
            (otwarty, "2027-05-01", "wspolnik", _NIP),
        ]
        # Okres z odtworzonym zgłoszeniem jest zablokowany dla poprawki, okres bez zgłoszenia nie.
        zamkniety_okres = podatki_wspolnik.OkresWspolnika(
            id=zamkniety,
            ubezpieczony_id=1,
            obowiazuje_od=date(2027, 1, 1),
            obowiazuje_do=date(2027, 2, 28),
            chorobowa=None,
        )
        assert "ZUA za ten okres już przygotowano" in podatki_wspolnik._zgloszony_okres(
            polaczenie, zamkniety_okres
        )
    finally:
        polaczenie.close()
