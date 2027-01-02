"""Testy `zmienione_artykuly`: jeden test na każdy punkt „Przyjęcie” kroku N15-3-14.

Teksty 1541, 1270 i 1098 są w `dane/ustawy/` bez zmian, tak jak w `/root/akty-eli`. Pozostałe przypadki piszą
tekst w teście, z wartościami przepisanymi z opisu kroku.
"""

from __future__ import annotations

import sys
from pathlib import Path

SCIEZKA_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCIEZKA_SCRIPTS))

import zmiany_ustawy as zu  # noqa: E402
from zmiany_ustawy import RodzajZmiany  # noqa: E402

DANE = Path(__file__).resolve().parent / "dane" / "ustawy"

PIT = "Ustawa z dnia 26 lipca 1991 r. o podatku dochodowym od osób fizycznych."
CIT = "Ustawa z dnia 15 lutego 1992 r. o podatku dochodowym od osób prawnych"
RYCZALT = (
    "Ustawa z dnia 20 listopada 1998 r. o zryczałtowanym podatku dochodowym od niektórych "
    "przychodów osiąganych przez osoby fizyczne."
)
VAT = "Ustawa z dnia 11 marca 2004 r. o podatku od towarów i usług"
ORDYNACJA = "Ustawa z dnia 29 sierpnia 1997 r. Ordynacja podatkowa."
KODEKS_PRACY = "Ustawa z dnia 26 czerwca 1974 r. Kodeks pracy."

AKTY_1541 = {"DU/1991/350": PIT, "DU/1992/86": CIT, "DU/1998/930": RYCZALT}


def _tekst(nazwa: str) -> str:
    return (DANE / nazwa).read_text(encoding="utf-8")


def test_9_1_du_2026_1541_liczba_i_rodzaje_zmian() -> None:
    odczyt = zu.zmienione_artykuly(_tekst("du-2026-1541.txt"), AKTY_1541)
    oczekiwane = {
        ("DU/1991/350", "art. 26", RodzajZmiany.UCHYLENIE),
        ("DU/1991/350", "art. 26", RodzajZmiany.ZMIANA),
        ("DU/1991/350", "art. 26gb", RodzajZmiany.UCHYLENIE),
        ("DU/1991/350", "art. 26i", RodzajZmiany.ZMIANA),
        ("DU/1991/350", "art. 52jb", RodzajZmiany.DODANIE),
        ("DU/1991/350", "art. 52jb", RodzajZmiany.ZMIANA),
        ("DU/1991/350", "art. 52jb", RodzajZmiany.UCHYLENIE),
        ("DU/1992/86", "art. 18eb", RodzajZmiany.UCHYLENIE),
        ("DU/1992/86", "art. 38eb", RodzajZmiany.DODANIE),
        ("DU/1992/86", "art. 38eb", RodzajZmiany.ZMIANA),
        ("DU/1992/86", "art. 38eb", RodzajZmiany.UCHYLENIE),
        ("DU/1998/930", "art. 11", RodzajZmiany.ZMIANA),
    }
    assert len(odczyt.zmiany) == 12
    assert odczyt.nieodczytane == ()
    assert {(z.eli_bazowy, z.jednostka, z.rodzaj) for z in odczyt.zmiany} == oczekiwane


def test_9_2_du_2026_1541_wejscie_w_zycie() -> None:
    odczyt = zu.zmienione_artykuly(_tekst("du-2026-1541.txt"), AKTY_1541)
    assert "1 stycznia 2027 r." in odczyt.wejscie_w_zycie
    assert "31 grudnia 2026 r." in odczyt.wejscie_w_zycie


def test_9_3_du_2026_1270_dodanie_z_szczegolem_ust_10a_10c() -> None:
    odczyt = zu.zmienione_artykuly(_tekst("du-2026-1270.txt"), {"DU/2004/535": VAT})
    wpisy = [
        z
        for z in odczyt.zmiany
        if z.eli_bazowy == "DU/2004/535" and z.jednostka == "art. 99" and z.rodzaj is RodzajZmiany.DODANIE
    ]
    assert len(wpisy) == 1
    assert "ust. 10a–10c" in wpisy[0].szczegoly
    # Nowe brzmienie w cudzysłowie zawiera artykuły, ale nie są to artykuły własne tej ustawy.
    assert "art. 138k" not in odczyt.wlasne_artykuly


def test_9_4_du_2026_1098_artykuly_wlasne_i_zmiany_ordynacji_i_ryczaltu() -> None:
    odczyt = zu.zmienione_artykuly(
        _tekst("du-2026-1098.txt"),
        {"DU/1997/926": ORDYNACJA, "DU/1998/930": RYCZALT, "DU/1991/350": PIT},
    )
    assert {"art. 1", "art. 26"} <= set(odczyt.wlasne_artykuly)
    assert {"DU/1997/926", "DU/1998/930"} <= {z.eli_bazowy for z in odczyt.zmiany}


def test_9_5_uchylenie_paragrafu_w_ordynacji() -> None:
    tekst = (
        "Art. 1. W ustawie z dnia 29 sierpnia 1997 r. – Ordynacja podatkowa (Dz. U. z 2026 r. poz. 622) "
        "w art. 81 uchyla się § 2b."
    )
    odczyt = zu.zmienione_artykuly(tekst, {"DU/1997/926": ORDYNACJA})
    assert odczyt.zmiany == (
        zu.ZmianaJednostki(
            eli_bazowy="DU/1997/926",
            jednostka="art. 81",
            rodzaj=RodzajZmiany.UCHYLENIE,
            szczegoly=("§ 2b",),
            fragment="W ustawie z dnia 29 sierpnia 1997 r. – Ordynacja podatkowa w art. 81 uchyla się § 2b.",
        ),
    )
    assert odczyt.nieodczytane == ()


def test_9_6_uchylenie_paragrafu_w_kodeksie_pracy() -> None:
    tekst = "Art. 1. W ustawie z dnia 26 czerwca 1974 r. – Kodeks pracy w art. 81 uchyla się § 2b."
    odczyt = zu.zmienione_artykuly(tekst, {"DU/1974/141": KODEKS_PRACY})
    assert [(z.eli_bazowy, z.jednostka, z.rodzaj) for z in odczyt.zmiany] == [
        ("DU/1974/141", "art. 81", RodzajZmiany.UCHYLENIE),
    ]


def test_9_7_niedomkniety_cudzyslow_idzie_w_calosci_do_nieodczytanych() -> None:
    tekst = (
        "Art. 1. W ustawie z dnia 29 sierpnia 1997 r. – Ordynacja podatkowa w art. 81 otrzymuje brzmienie: "
        "„1. Nowy tekst."
    )
    odczyt = zu.zmienione_artykuly(tekst, {"DU/1997/926": ORDYNACJA})
    assert odczyt.zmiany == ()
    assert len(odczyt.nieodczytane) == 1
    assert "Ordynacja podatkowa" in odczyt.nieodczytane[0]
    assert "Nowy tekst." in odczyt.nieodczytane[0]


def test_9_8_punkt_zostaje_a_przypis_znika() -> None:
    tekst = (
        "Art. 1. W ustawie z dnia 26 lipca 1991 r. o podatku dochodowym od osób fizycznych "
        "wprowadza się następujące zmiany:\n"
        "10) w art. 60 uchyla się ust. 2;\n"
        "10) Zmiany tekstu jednolitego wymienionej ustawy zostały ogłoszone w Dz. U. z 2026 r. poz. 592.\f"
        "11) w art. 61 uchyla się ust. 3;"
    )
    odczyt = zu.zmienione_artykuly(tekst, {"DU/1991/350": PIT})
    jednostki = {(z.jednostka, z.rodzaj) for z in odczyt.zmiany}
    assert ("art. 60", RodzajZmiany.UCHYLENIE) in jednostki
    assert ("art. 61", RodzajZmiany.UCHYLENIE) in jednostki
    assert all("Zmiany tekstu jednolitego" not in z.fragment for z in odczyt.zmiany)
    assert odczyt.nieodczytane == ()


def test_9_9_dodanie_zakresu_artykulow() -> None:
    tekst = (
        "Art. 1. W ustawie z dnia 11 marca 2004 r. o podatku od towarów i usług wprowadza się "
        "następujące zmiany:\n"
        "1) w art. 2 po pkt 46 dodaje się art. 138h–138zb."
    )
    odczyt = zu.zmienione_artykuly(tekst, {"DU/2004/535": VAT})
    assert [(z.eli_bazowy, z.jednostka, z.rodzaj) for z in odczyt.zmiany] == [
        ("DU/2004/535", "art. 138h–138zb", RodzajZmiany.DODANIE),
    ]


def test_9_10_brak_artykulu_o_wejsciu_w_zycie() -> None:
    tekst = (
        "Art. 1. W ustawie z dnia 26 lipca 1991 r. o podatku dochodowym od osób fizycznych "
        "wprowadza się następujące zmiany:\n"
        "1) w art. 60 uchyla się ust. 2;"
    )
    odczyt = zu.zmienione_artykuly(tekst, {"DU/1991/350": PIT})
    assert odczyt.wejscie_w_zycie == "nie odczytano, sprawdź w tekście aktu"


def test_du_2026_1098_37_artykulow_wlasnych_z_35cb_i_35cc() -> None:
    odczyt = zu.zmienione_artykuly(
        _tekst("du-2026-1098.txt"),
        {"DU/1997/926": ORDYNACJA, "DU/1998/930": RYCZALT, "DU/1991/350": PIT},
    )
    assert len(odczyt.wlasne_artykuly) == 37
    assert {"art. 35cb", "art. 35cc"} <= set(odczyt.wlasne_artykuly)
    # Art. 35ca stoi w cudzysłowie nowego tekstu, więc nie jest artykułem własnym tej ustawy.
    assert "art. 35ca" not in odczyt.wlasne_artykuly


def test_przypis_korpusu_nie_trafia_do_nieodczytanych() -> None:
    tekst = (
        "Art. 1. W ustawie z dnia 26 lipca 1991 r. o podatku dochodowym od osób fizycznych "
        "wprowadza się następujące zmiany:\n"
        "[przypis 1)] Zmiany tekstu jednolitego wymienionej ustawy zostały ogłoszone w Dz. U. z 2026 r. poz. 592.\n"
        "1) w art. 60 uchyla się ust. 2;"
    )
    odczyt = zu.zmienione_artykuly(tekst, {"DU/1991/350": PIT})
    assert odczyt.nieodczytane == ()
    assert [(z.jednostka, z.rodzaj) for z in odczyt.zmiany] == [("art. 60", RodzajZmiany.UCHYLENIE)]


def test_cytat_artykulu_konczy_sie_przed_nastepnym_artykulem() -> None:
    # Cytat zaczynający wiersz od „Art.” to jeden artykuł, więc nagłówek Art. 2 go kończy, mimo braku domknięcia.
    tekst = (
        "Art. 1. W ustawie z dnia 26 lipca 1991 r. o podatku dochodowym od osób fizycznych "
        "w art. 60 otrzymuje brzmienie:\n"
        "„Art. 60. Nowy tekst.\n"
        "Art. 2. Ustawa wchodzi w życie z dniem 1 stycznia 2027 r."
    )
    odczyt = zu.zmienione_artykuly(tekst, {"DU/1991/350": PIT})
    assert [(z.jednostka, z.rodzaj) for z in odczyt.zmiany] == [("art. 60", RodzajZmiany.ZMIANA)]
    assert odczyt.wlasne_artykuly == ("art. 2",)
    assert odczyt.nieodczytane == ()


def test_cytat_rozdzialu_zawiera_artykuly_i_nie_sa_wlasne() -> None:
    # Cytat rozdziału zawiera całe artykuły, więc nagłówek Art. 138k w środku nie kończy cytatu.
    tekst = (
        "Art. 1. W ustawie z dnia 26 lipca 1991 r. o podatku dochodowym od osób fizycznych "
        "wprowadza się następujące zmiany:\n"
        "1) w dziale XII dodaje się rozdział 11 w brzmieniu:\n"
        "„Rozdział 11\n"
        "Art. 138k. Ilekroć w niniejszym rozdziale jest mowa o:”\n"
        "Art. 2. Ustawa wchodzi w życie z dniem 1 stycznia 2027 r."
    )
    odczyt = zu.zmienione_artykuly(tekst, {"DU/1991/350": PIT})
    assert odczyt.zmiany == ()
    assert odczyt.wlasne_artykuly == ("art. 2",)
