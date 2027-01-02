"""Przykład jako przypadek: dane spłaszczone kropką, pola z wyniku i ustaleń, bez liczenia."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

from porownanie.przyklady import jako_przypadek
from przyklady.format import Oczekiwane, OdmowaPrzykladu, Przyklad

_BAZA = Przyklad(
    id="pit/prog_zaliczki/001",
    opis="Dochód od początku roku równy kwocie, od której powstaje obowiązek zaliczki.",
    na_dzien=date(2027, 3, 31),
    cechy={"forma": "JDG", "ksiega": "KPIR", "opodatkowanie": "SKALA", "vat": "CZYNNY"},
    dane={"dochod_od_poczatku_roku": Decimal("30000.00")},
    brak=(),
    dni_wolne=(),
    fakty=(),
    okresy=(),
    podstawy=(),
    pominiete=(),
    rachunek=(),
    oczekiwane=Oczekiwane(
        kwoty=(("prog", Decimal("30000")),),
        ustalenia=(("prog_przekroczony", False),),
        odmowa=None,
    ),
    autor=None,
    sprawdzenie=None,
    uzgodnienie=None,
)


def test_identyfikator_ma_prefiks_i_modul_z_pierwszego_segmentu() -> None:
    przypadek = jako_przypadek(_BAZA)

    assert przypadek.id == "przyklad:pit/prog_zaliczki/001"
    assert przypadek.modul == "pit"
    assert przypadek.na_dzien == date(2027, 3, 31)


def test_cechy_idą_w_kolejności_forma_ksiega_opodatkowanie_vat() -> None:
    assert jako_przypadek(_BAZA).cechy == ("JDG", "KPIR", "SKALA", "CZYNNY")


def test_kwota_w_danych_zostaje_napisem_z_groszami() -> None:
    assert jako_przypadek(_BAZA).dane == (("dochod_od_poczatku_roku", "30000.00"),)


def test_lista_tabel_dostaje_numer_od_zera_a_bool_małymi_literami() -> None:
    przyklad = replace(
        _BAZA,
        dane={
            "pozycje": (
                {"netto": Decimal("100.00"), "zwrot": False},
                {"netto": Decimal("250.50"), "dzien": date(2026, 10, 20)},
            ),
        },
    )

    assert jako_przypadek(przyklad).dane == (
        ("pozycje.0.netto", "100.00"),
        ("pozycje.0.zwrot", "false"),
        ("pozycje.1.netto", "250.50"),
        ("pozycje.1.dzien", "2026-10-20"),
    )


def test_pola_to_kwoty_potem_ustalenia_w_kolejności_przykładu() -> None:
    przyklad = replace(
        _BAZA,
        oczekiwane=Oczekiwane(
            kwoty=(("prog", Decimal("30000")), ("zaliczka", Decimal("0"))),
            ustalenia=(("prog_przekroczony", False),),
            odmowa=None,
        ),
    )

    assert jako_przypadek(przyklad).pola == ("prog", "zaliczka", "prog_przekroczony")


def test_odmowa_porównuje_się_jako_jedno_pole_gwiazdka() -> None:
    przyklad = replace(
        _BAZA,
        oczekiwane=Oczekiwane(
            kwoty=(),
            ustalenia=(),
            odmowa=OdmowaPrzykladu(kod="przepisy.brak_reguly", pole=None, z=(), podstawy=()),
        ),
    )

    assert jako_przypadek(przyklad).pola == ("*",)


def test_brak_przechodzi_bez_zmian_i_nie_trafia_do_danych() -> None:
    przyklad = replace(_BAZA, dane={}, brak=("dochod_od_poczatku_roku",))

    przypadek = jako_przypadek(przyklad)

    assert przypadek.brak == ("dochod_od_poczatku_roku",)
    assert przypadek.dane == ()
