"""Gotowość modułów dla firmy: tabela P1, losy tabel i wpisy GOTOWE."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.przeniesienie import gotowosc
from eliczydlo.przeniesienie.gotowosc import Gotowosc, brakujace
from eliczydlo.silnik.firma import (
    DOPUSZCZALNE,
    Cechy,
    Firma,
    Forma,
    Ksiega,
    Opodatkowanie,
    OkresCech,
    StatusVat,
    Wspolnik,
)
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.wybor import Gdy

STALE = ("rdzen", "faktury", "bank", "vat", "ordynacja", "pcc")

# Tabela P1 z planu, przepisana ręcznie. Oczekiwane wartości nie są liczone funkcją testowaną.
P1: dict[tuple[Forma, Ksiega, Opodatkowanie], tuple[str, ...]] = {
    (Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA): ("kpir", "pit", "zus"),
    (Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY): ("kpir", "pit", "zus"),
    (Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT): ("ryczalt", "zus"),
    (Forma.JDG, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.SKALA): ("ksiegi", "pit", "zus"),
    (Forma.JDG, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.LINIOWY): ("ksiegi", "pit", "zus"),
    (Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW): ("kpir", "pit", "zus"),
    (Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.U_WSPOLNIKOW): ("ryczalt", "zus"),
    (Forma.SPOLKA_CYWILNA, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.U_WSPOLNIKOW): ("ksiegi", "pit", "zus"),
    (Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT): ("ksiegi", "cit"),
    (Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI): ("ksiegi", "cit"),
}


def _cechy(forma: Forma, ksiega: Ksiega, opodatkowanie: Opodatkowanie) -> Cechy:
    return Cechy(forma, ksiega, opodatkowanie, StatusVat.CZYNNY)


def _firma(*okresy: OkresCech, wspolnicy: tuple[Wspolnik, ...] = ()) -> Firma:
    return Firma(id="F01", nazwa="Firma Próbna F01", okresy=okresy, wspolnicy=wspolnicy)


def _okres(cechy: Cechy, od: date = date(2026, 1, 1), do: date | None = None) -> OkresCech:
    return OkresCech(Okno(od, do), cechy)


def test_tabela_p1_obejmuje_dwadziescia_zestawow_dopuszczalnych() -> None:
    assert len(DOPUSZCZALNE) == 20
    assert len(P1) == 10
    assert {(c.forma, c.ksiega, c.opodatkowanie) for c in DOPUSZCZALNE} == set(P1)


def _id_zestawu(cechy: Cechy) -> str:
    return f"{cechy.forma.name}-{cechy.ksiega.name}-{cechy.opodatkowanie.name}-{cechy.vat.name}"


@pytest.mark.parametrize("cechy", DOPUSZCZALNE, ids=_id_zestawu)
def test_kazdy_z_dwudziestu_zestawow_daje_dokladnie_moduly_z_tabeli_p1(cechy: Cechy) -> None:
    oczekiwane = tuple(sorted(STALE + P1[(cechy.forma, cechy.ksiega, cechy.opodatkowanie)]))

    assert brakujace(_firma(_okres(cechy)), frozenset()) == oczekiwane


def test_jdg_na_kpir_bez_plac_nie_wymaga_place_a_wiersz_lista_plac_go_dodaje() -> None:
    firma = _firma(_okres(_cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA)))

    assert "place" not in brakujace(firma, frozenset())
    assert brakujace(firma, frozenset({"lista_plac"})) == tuple(sorted(STALE + ("kpir", "pit", "zus", "place")))


def test_ryczaltowiec_z_jednym_srodkiem_trwalym_wymaga_kpir() -> None:
    firma = _firma(_okres(_cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT)))

    assert "kpir" not in brakujace(firma, frozenset())
    assert "kpir" in brakujace(firma, frozenset({"srodek_trwaly"}))


def test_firma_po_zmianie_ze_skali_na_ryczalt_wymaga_pit_kpir_i_ryczalt() -> None:
    firma = _firma(
        _okres(_cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA), date(2026, 1, 1), date(2026, 6, 30)),
        _okres(_cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT), date(2026, 7, 1)),
    )

    assert brakujace(firma, frozenset()) == tuple(sorted(STALE + ("kpir", "pit", "ryczalt", "zus")))


def _gotowe_spolki_pit_tylko_na_skali(monkeypatch: pytest.MonkeyPatch) -> None:
    # Spółka ma pit dla własnego układu, a wspólnik na skali. Wspólnik liniowy tego pit nie pokrywa.
    gotowe_bez_pit = tuple(Gotowosc(modul, Gdy()) for modul in STALE + ("kpir", "zus"))
    monkeypatch.setattr(
        gotowosc,
        "GOTOWE",
        (
            Gotowosc("pit", Gdy(forma=(Forma.SPOLKA_CYWILNA,), opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,))),
            Gotowosc("pit", Gdy(opodatkowanie=(Opodatkowanie.SKALA,))),
            *gotowe_bez_pit,
        ),
    )


def test_spolka_cywilna_na_kpir_z_wspolnikiem_liniowym_nie_jest_gotowa_gdy_pit_ma_tylko_skale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _gotowe_spolki_pit_tylko_na_skali(monkeypatch)
    wspolnik_liniowy = Wspolnik(
        id="W01",
        nazwa="Wspólnik Próbny",
        udzial_licznik=1,
        udzial_mianownik=2,
        opodatkowanie=Opodatkowanie.LINIOWY,
        okno=Okno(date(2026, 1, 1), None),
    )
    firma = _firma(
        _okres(_cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW)),
        wspolnicy=(wspolnik_liniowy,),
    )

    assert brakujace(firma, frozenset()) == ("pit",)


def test_spolka_cywilna_z_wspolnikiem_skalowym_jest_gotowa_gdy_pit_ma_skale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _gotowe_spolki_pit_tylko_na_skali(monkeypatch)
    wspolnik_skalowy = Wspolnik(
        id="W01",
        nazwa="Wspólnik Próbny",
        udzial_licznik=1,
        udzial_mianownik=2,
        opodatkowanie=Opodatkowanie.SKALA,
        okno=Okno(date(2026, 1, 1), None),
    )
    firma = _firma(
        _okres(_cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW)),
        wspolnicy=(wspolnik_skalowy,),
    )

    assert brakujace(firma, frozenset()) == ()


def test_wiersz_oss_przy_gotowym_vat_daje_brak_kwoty_oss_i_ioss(monkeypatch: pytest.MonkeyPatch) -> None:
    firma = _firma(_okres(_cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA)))
    gotowe = tuple(Gotowosc(modul, Gdy()) for modul in STALE + ("kpir", "pit", "zus"))
    monkeypatch.setattr(gotowosc, "GOTOWE", gotowe)

    assert brakujace(firma, frozenset({"oss_rejestracja"})) == ("kwoty OSS i IOSS",)
    assert brakujace(firma, frozenset()) == ()
