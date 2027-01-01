"""Migracja 0353 — `dekret_roznicy_id` przy dawnych domknięciach walutowych.

Końcowy INSERT migracji zakłada wiersz `wyciag_pozycja_dekret_wplaty` dla każdego domknięcia sprzed niej, także
walutowego. Dekret różnicy kursowej wskazuje tylko wtedy, gdy pasuje dokładnie jeden dekret o opisie
„Różnica kursowa przy zapłacie: <opis pozycji>” i dacie waluty pozycji. Przy dwóch zostaje NULL, czyli blokada
czynnej różnicy nie działa.

Baza sprzed 0353 nie ma tych wierszy. Test zapisuje je bieżącym kodem, usuwa, a potem uruchamia końcowy INSERT
wzięty wprost z pliku migracji.
"""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.core import db
from eliczydlo.ksiegi import dekretacja as ksiegi_dekretacja
from tests.stare_fikstury import NIP_TESTOWY
from tests.test_ksiegi_roznica_kursowa_zaplaty import (  # noqa: F401 (fikstura spolka)
    _ZAPLATA,
    _zadekretuj,
    _zaplac_z_wyciagu,
    spolka,
)


def _koncowy_insert_0353() -> str:
    plik = next(p for p in db.dostepne_migracje() if p.stem.startswith("0353_"))
    tekst = plik.read_text(encoding="utf-8")
    return tekst[tekst.rindex("INSERT OR IGNORE INTO wyciag_pozycja_dekret_wplaty") :]


def _odtworz_stan_sprzed_0353(conn) -> None:
    conn.execute("DELETE FROM wyciag_pozycja_dekret_wplaty")
    conn.execute(_koncowy_insert_0353())
    conn.commit()


def test_dawne_domkniecie_walutowe_wskazuje_jedyny_pasujacy_dekret_roznicy(spolka) -> None:
    """Zakup 1230,00 EUR po kursie 4,3100 (zobowiązanie 5301,30 zł) zapłacony z rachunku w złotych 5350,00 zł.
    Różnica 48,70 zł to jedyny dekret o opisie „Różnica kursowa przy zapłacie: Zapłata FZ EUR/2027” z dnia 20.03.2027.
    Wiersz zapisany przez bieżący kod ma ten dekret, a po odtworzeniu stanu sprzed 0353 migracja ma go wskazać."""
    cfg, conn = spolka
    faktura_id, _ = _zadekretuj(cfg, conn)
    _zaplac_z_wyciagu(cfg, conn, faktura_id, "-5350.00")
    roznica_id = conn.execute("SELECT dekret_roznicy_id FROM wyciag_pozycja_dekret_wplaty").fetchone()[0]
    assert roznica_id is not None

    _odtworz_stan_sprzed_0353(conn)

    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja_dekret_wplaty").fetchone()[0] == 1
    assert conn.execute("SELECT dekret_roznicy_id FROM wyciag_pozycja_dekret_wplaty").fetchone()[0] == roznica_id


def test_dawne_domkniecie_z_dwoma_pasujacymi_dekretami_zostawia_null(spolka) -> None:
    """Ta sama zapłata 5350,00 zł, a obok drugi dekret o tym samym opisie i dacie waluty (48,70 zł). Migracja nie
    zgaduje, który z dwóch dekretów to różnica tej pozycji, więc `dekret_roznicy_id` zostaje NULL."""
    cfg, conn = spolka
    faktura_id, _ = _zadekretuj(cfg, conn)
    _zaplac_z_wyciagu(cfg, conn, faktura_id, "-5350.00")
    ksiegi_dekretacja.zadekretuj(
        conn,
        wzor=ksiegi_dekretacja.schemat("wplata_od_odbiorcy"),
        kwoty=ksiegi_dekretacja.KwotyDokumentu(netto=Decimal("0.00"), vat=Decimal("0.00"), brutto=Decimal("48.70")),
        data_operacji=_ZAPLATA,
        data_zaksiegowania=_ZAPLATA,
        opis="Różnica kursowa przy zapłacie: Zapłata FZ EUR/2027",
        nip=NIP_TESTOWY,
    )
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM dekret WHERE opis = 'Różnica kursowa przy zapłacie: Zapłata FZ EUR/2027' "
            "AND storno_do_dekretu_id IS NULL"
        ).fetchone()[0]
        == 2
    )

    _odtworz_stan_sprzed_0353(conn)

    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja_dekret_wplaty").fetchone()[0] == 1
    assert conn.execute("SELECT dekret_roznicy_id FROM wyciag_pozycja_dekret_wplaty").fetchone()[0] is None
