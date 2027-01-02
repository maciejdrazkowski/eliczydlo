"""Rozstrzygnięcia: każdy brak z Przyjęcia daje braki, a poprawny wpis daje pustą listę."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from porownanie import rozstrzygniecia
from porownanie.model import Obserwacja, Rodzaj, Roznica
from porownanie.rozstrzygniecia import (
    BladRozstrzygniecia,
    Miejsce,
    Racja,
    Rozstrzygniecie,
    lista_zmian,
    wczytaj,
    zastosuj,
)
from przyklady.format import Oczekiwane, OdmowaPrzykladu, Przyklad, Sprawdzenie

PRZYKLAD = "pit/zaliczka_liniowa/004"
PRZYPADEK_PRZYKLADU = f"przyklad:{PRZYKLAD}"
FIRMA = "firma:F02/pit/003"
OPIS = "Zaliczka liczy się od przychodu, a nie od dochodu po odliczeniach."
RACHUNEK = "1500.00 x 0.19 = 285.00"
PRZYPADKI = frozenset({PRZYPADEK_PRZYKLADU, FIRMA})


def _przyklad(
    kwoty: tuple[tuple[str, Decimal], ...] = (("zaliczka", Decimal("285.00")),),
    odmowa: OdmowaPrzykladu | None = None,
    ze_sprawdzeniem: bool = True,
) -> Przyklad:
    oczekiwane = Oczekiwane(kwoty=kwoty, ustalenia=(), odmowa=odmowa)
    sprawdzenie = (
        Sprawdzenie(
            sesja="B",
            dzien=date(2027, 1, 20),
            skrot="0" * 64,
            podstawy=(),
            rachunek=RACHUNEK,
            oczekiwane=oczekiwane,
        )
        if ze_sprawdzeniem
        else None
    )
    return Przyklad(
        id=PRZYKLAD,
        opis="Przychód 1500 zł, stawka 19 procent.",
        na_dzien=date(2027, 1, 31),
        cechy={"forma": "JDG", "ksiega": "KPIR", "opodatkowanie": "LINIOWY", "vat": "CZYNNY"},
        dane={},
        brak=(),
        dni_wolne=(),
        fakty=(),
        okresy=(),
        podstawy=(),
        pominiete=(),
        rachunek=(),
        oczekiwane=oczekiwane,
        autor=None,
        sprawdzenie=sprawdzenie,
        uzgodnienie=None,
    )


def _kwota(pole: str, wartosc: str) -> Obserwacja:
    return Obserwacja(pole=pole, rodzaj=Rodzaj.KWOTA, wartosc=wartosc)


def _roznica(przypadek: str, stary: str, nowy: str) -> Roznica:
    return Roznica(
        przypadek=przypadek,
        pole="zaliczka",
        stary=_kwota("zaliczka", stary),
        nowy=_kwota("zaliczka", nowy),
    )


def _miejsce_przykladu(stary: str = "286.00", nowy: str = "285.00") -> Miejsce:
    return Miejsce(
        przypadek=PRZYPADEK_PRZYKLADU,
        pole="zaliczka",
        stary=_kwota("zaliczka", stary),
        nowy=_kwota("zaliczka", nowy),
        rachunek=RACHUNEK,
    )


def _miejsce_firmy(rachunek: str = RACHUNEK, nowy: str = "285.00") -> Miejsce:
    return Miejsce(
        przypadek=FIRMA,
        pole="zaliczka",
        stary=_kwota("zaliczka", "286.00"),
        nowy=_kwota("zaliczka", nowy),
        rachunek=rachunek,
    )


def _wpis(*miejsca: Miejsce, przyklad: str = PRZYKLAD) -> Rozstrzygniecie:
    return Rozstrzygniecie(racja=Racja.NOWY, przyklad=przyklad, opis=OPIS, miejsca=miejsca)


def _roznice(nowy: str = "285.00") -> tuple[Roznica, ...]:
    return (
        _roznica(PRZYPADEK_PRZYKLADU, "286.00", nowy),
        _roznica(FIRMA, "286.00", nowy),
    )


def _zapisz(katalog: Path, modul: str, nazwa: str, tresc: str) -> None:
    folder = katalog / modul
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{nazwa}.toml").write_text(tresc, encoding="utf-8")


WPIS_TOML = """\
racja = "NOWY"
przyklad = "pit/zaliczka_liniowa/004"
opis = "Zaliczka liczy się od przychodu, a nie od dochodu po odliczeniach."
[[miejsce]]
przypadek = "przyklad:pit/zaliczka_liniowa/004"
pole = "zaliczka"
stary = { rodzaj = "KWOTA", wartosc = "286.00" }
nowy = { rodzaj = "KWOTA", wartosc = "285.00" }
[[miejsce]]
przypadek = "firma:F02/pit/003"
pole = "zaliczka"
stary = { rodzaj = "KWOTA", wartosc = "286.00" }
nowy = { rodzaj = "KWOTA", wartosc = "285.00" }
rachunek = "1500.00 x 0.19 = 285.00"
"""


def test_poprawny_wpis_daje_pusta_liste_brakow() -> None:
    braki = zastosuj(_roznice(), (_wpis(_miejsce_przykladu(), _miejsce_firmy()),), (_przyklad(),), PRZYPADKI)

    assert braki == ()


def test_wpis_bez_przykladu_daje_brak() -> None:
    braki = zastosuj(_roznice(), (_wpis(_miejsce_przykladu(), _miejsce_firmy()),), (), PRZYPADKI)

    assert braki == (f"{PRZYKLAD}: wpis bez przykładu",)


def test_przyklad_bez_sprawdzenia_daje_brak() -> None:
    braki = zastosuj(
        _roznice(),
        (_wpis(_miejsce_przykladu(), _miejsce_firmy()),),
        (_przyklad(ze_sprawdzeniem=False),),
        PRZYPADKI,
    )

    assert braki == (f"{PRZYKLAD}: przykład bez [sprawdzenie]",)


def test_wynik_przykladu_inny_niz_nowy_daje_brak() -> None:
    # Przykład liczy 285.01, a wpis podaje 285.00: wpis nie opisuje tego, co liczy reguła.
    braki = zastosuj(
        _roznice(),
        (_wpis(_miejsce_przykladu(), _miejsce_firmy()),),
        (_przyklad(kwoty=(("zaliczka", Decimal("285.01")),)),),
        PRZYPADKI,
    )

    assert braki == (f"{PRZYKLAD}: wynik przykładu różni się od nowego",)


def test_nieaktualna_wartosc_daje_brak_dla_kazdego_miejsca() -> None:
    # Porównanie dalej daje 285.01, a wpis ma 285.00, więc wpis jest nieaktualny.
    braki = zastosuj(
        _roznice(nowy="285.01"),
        (_wpis(_miejsce_przykladu(), _miejsce_firmy()),),
        (_przyklad(),),
        PRZYPADKI,
    )

    assert braki == (
        f"{PRZYKLAD}: miejsce {PRZYPADEK_PRZYKLADU} zaliczka nie zgadza się z porównaniem",
        f"{PRZYKLAD}: miejsce {FIRMA} zaliczka nie zgadza się z porównaniem",
    )


def test_miejsce_firmowe_bez_rachunku_daje_brak() -> None:
    braki = zastosuj(
        _roznice(),
        (_wpis(_miejsce_przykladu(), _miejsce_firmy(rachunek="")),),
        (_przyklad(),),
        PRZYPADKI,
    )

    assert braki == (f"{PRZYKLAD}: miejsce {FIRMA} bez rachunek",)


def test_pierwsze_miejsce_musi_byc_przykladem_gdy_stary_program_ma_funkcje() -> None:
    braki = zastosuj(
        _roznice(),
        (_wpis(_miejsce_firmy(), _miejsce_przykladu()),),
        (_przyklad(),),
        PRZYPADKI,
    )

    assert braki == (f"{PRZYKLAD}: pierwsze miejsce nie jest przykładem",)


def test_pierwsze_miejsce_firmowe_dozwolone_gdy_stary_program_nie_ma_funkcji() -> None:
    brak_funkcji = Obserwacja(pole="zaliczka", rodzaj=Rodzaj.BRAK_FUNKCJI, wartosc="")
    firma = Miejsce(
        przypadek=FIRMA,
        pole="zaliczka",
        stary=brak_funkcji,
        nowy=_kwota("zaliczka", "285.00"),
        rachunek=RACHUNEK,
    )
    roznice = (
        Roznica(
            przypadek=FIRMA,
            pole="zaliczka",
            stary=brak_funkcji,
            nowy=_kwota("zaliczka", "285.00"),
        ),
    )

    braki = zastosuj(roznice, (_wpis(firma),), (_przyklad(),), PRZYPADKI)

    assert braki == ()


def test_odmowa_wobec_kwoty_zapisana_jako_odmowa_i_wynik_daje_kod_zero() -> None:
    odmowa = Obserwacja(pole="*", rodzaj=Rodzaj.ODMOWA, wartosc="przepisy.brak_reguly")
    wynik = Obserwacja(pole="*", rodzaj=Rodzaj.WYNIK, wartosc="zaliczka=285.00")
    miejsce = Miejsce(
        przypadek=PRZYPADEK_PRZYKLADU,
        pole="*",
        stary=odmowa,
        nowy=wynik,
        rachunek=RACHUNEK,
    )
    roznice = (Roznica(przypadek=PRZYPADEK_PRZYKLADU, pole="*", stary=odmowa, nowy=wynik),)

    braki = zastosuj(roznice, (_wpis(miejsce),), (_przyklad(),), PRZYPADKI)

    assert braki == ()


def test_wczytaj_czyta_wpis_z_pliku_w_ksztalcie_kontraktu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rozstrzygniecia, "KATALOG", tmp_path)
    _zapisz(tmp_path, "pit", "001", WPIS_TOML)

    wpisy = wczytaj("pit")

    assert len(wpisy) == 1
    wpis = wpisy[0]
    assert wpis.racja is Racja.NOWY
    assert wpis.przyklad == PRZYKLAD
    assert wpis.miejsca[0] == Miejsce(
        przypadek=PRZYPADEK_PRZYKLADU,
        pole="zaliczka",
        stary=_kwota("zaliczka", "286.00"),
        nowy=_kwota("zaliczka", "285.00"),
        rachunek="",
    )
    assert wpis.miejsca[1].rachunek == RACHUNEK


def test_wczytaj_odmowe_i_wynik_z_tabel_kontraktu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rozstrzygniecia, "KATALOG", tmp_path)
    _zapisz(
        tmp_path,
        "pit",
        "001",
        """\
racja = "OBA_DOPUSZCZALNE"
przyklad = "pit/zaliczka_liniowa/004"
opis = "Odmowa przy kwocie 285.00."
[[miejsce]]
przypadek = "przyklad:pit/zaliczka_liniowa/004"
pole = "*"
stary = { rodzaj = "ODMOWA", wartosc = "przepisy.brak_reguly" }
nowy = { rodzaj = "WYNIK", wartosc = "zaliczka=285.00" }
""",
    )

    miejsce = wczytaj("pit")[0].miejsca[0]

    assert miejsce.stary == Obserwacja(pole="*", rodzaj=Rodzaj.ODMOWA, wartosc="przepisy.brak_reguly")
    assert miejsce.nowy == Obserwacja(pole="*", rodzaj=Rodzaj.WYNIK, wartosc="zaliczka=285.00")


def test_lista_zmian_daje_jedno_zdanie_na_wpis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rozstrzygniecia, "KATALOG", tmp_path)
    _zapisz(tmp_path, "pit", "001", WPIS_TOML)
    _zapisz(
        tmp_path,
        "pit",
        "002",
        WPIS_TOML.replace("Zaliczka liczy się", "Podatek liczy się"),
    )

    assert lista_zmian("pit") == (
        "Zaliczka liczy się od przychodu, a nie od dochodu po odliczeniach.\n"
        "Podatek liczy się od przychodu, a nie od dochodu po odliczeniach.\n"
    )


def test_modul_bez_katalogu_nie_ma_wpisow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rozstrzygniecia, "KATALOG", tmp_path)

    assert wczytaj("vat") == ()
    assert lista_zmian("vat") == ""


def test_nieznana_racja_wskazuje_plik_i_pole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rozstrzygniecia, "KATALOG", tmp_path)
    _zapisz(tmp_path, "pit", "001", WPIS_TOML.replace('racja = "NOWY"', 'racja = "STARY"'))

    with pytest.raises(BladRozstrzygniecia, match="001.toml: racja"):
        wczytaj("pit")


def test_kwota_nieliczbowa_wskazuje_pole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rozstrzygniecia, "KATALOG", tmp_path)
    zla = WPIS_TOML.replace(
        'nowy = { rodzaj = "KWOTA", wartosc = "285.00" }',
        'nowy = { rodzaj = "KWOTA", wartosc = "dwiescie" }',
        1,
    )
    _zapisz(tmp_path, "pit", "001", zla)

    with pytest.raises(BladRozstrzygniecia, match="miejsce.nowy.wartosc: oczekiwano liczby"):
        wczytaj("pit")


def test_wpis_bez_miejsc_jest_bledem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rozstrzygniecia, "KATALOG", tmp_path)
    _zapisz(tmp_path, "pit", "001", WPIS_TOML.split("[[miejsce]]")[0])

    with pytest.raises(BladRozstrzygniecia, match="miejsce"):
        wczytaj("pit")
