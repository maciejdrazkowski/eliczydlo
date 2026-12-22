"""`podatki.mikrorachunek` — numer mikrorachunku podatkowego
wyliczany deterministycznie z NIP.

Dwa przypadki regresyjne (`test_numer_nip_same_jedynki_zweryfikowane_na_zywo`,
`test_numer_nip_mieszany_zweryfikowany_na_zywo`) to NIE wymyślone dane —
to dosłowne wyniki dwóch zapytań do oficjalnego generatora Ministerstwa
Finansów (https://www.podatki.gov.pl/generator-mikrorachunku-podatkowego,
patrz docstring modułu `podatki/mikrorachunek.py`). Rozjazd
między opisami algorytmu w internecie dotyczył jednego konkretnego
szczegółu — czy NIP wewnątrz 12-cyfrowej strefy jest dopełniany zerami
z przodu czy z tyłu — i te dwa przykłady rozstrzygają to pytanie
empirycznie, nie przez wybór jednego z dwóch sprzecznych opisów."""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError
import pytest

from eliczydlo.podatki import mikrorachunek


def test_numer_nip_same_jedynki_zweryfikowane_na_zywo():
    """NIP 1111111111 -> PL74 1010 0071 2222 1111 1111 1100, dosłowny
    wynik oficjalnego generatora MF."""
    assert mikrorachunek.numer_z_odstepami("1111111111") == (
        "PL74 1010 0071 2222 1111 1111 1100"
    )


def test_numer_nip_mieszany_zweryfikowany_na_zywo():
    """NIP 2134567890 -> PL77 1010 0071 2222 2134 5678 9000, drugi
    niezależny wynik tego samego generatora — dowodzi, że dopełnienie
    zerami jest NA KOŃCU (2134567890 + "00"), nie z przodu: gdyby zera
    szły z przodu, korpus kończyłby się na "...567890", a kończy się na
    "...789000"."""
    assert mikrorachunek.numer_z_odstepami("2134567890") == (
        "PL77 1010 0071 2222 2134 5678 9000"
    )


def test_numer_bez_odstepow_ma_28_znakow():
    surowy = mikrorachunek.numer("1111111111")
    assert surowy == "PL74101000712222111111111100"
    assert len(surowy) == 28  # "PL" + 26-znakowy NRB


def test_numer_akceptuje_nip_z_myslnikami_i_spacjami():
    """Wpisany NIP bywa sformatowany („112-200-30-17") — czyszczenie
    idzie tą samą granicą co `core.kwoty.parsuj_kwote`: przyjmij, co
    wpisał człowiek, zwróć czysty wynik."""
    assert mikrorachunek.numer("112-200-30-17") == mikrorachunek.numer("1122003017")
    assert mikrorachunek.numer(" 1122003017 ") == mikrorachunek.numer("1122003017")


def test_numer_odrzuca_nip_o_zlej_dlugosci():
    with pytest.raises(NieprawidloweDaneError, match="10 cyfr"):
        mikrorachunek.numer("123456789")  # 9 cyfr


def test_numer_odrzuca_nip_z_literami():
    with pytest.raises(NieprawidloweDaneError):
        mikrorachunek.numer("11220030AB")


def test_numer_deterministyczny():
    """Ten sam NIP zawsze daje ten sam numer — tak jak generator MF
   ."""
    assert mikrorachunek.numer("1122003017") == mikrorachunek.numer("1122003017")


def test_cyfra_kontrolna_zalezy_od_tresci_nip():
    """Sanity check algorytmu: dwa różne NIP-y muszą (w tych dwóch
    zweryfikowanych przypadkach) dać różne cyfry kontrolne — cyfra
    kontrolna faktycznie zależy od treści NIP-u, nie jest stałą omyłkowo
    wpisaną na sztywno."""
    a = mikrorachunek.numer("1111111111")
    b = mikrorachunek.numer("2134567890")
    assert a[:4] != b[:4]  # "PL" + dwucyfrowa liczba kontrolna


def test_okres_przelewu_zapis_z_objasnien_formularza():
    """Pole „okres” wzoru formularza przelewu na rachunek organu
    podatkowego (Dz.U. 2026 poz. 537): rok dwiema cyframi, `M`, dwucyfrowy
    numer miesiąca. „25M02” to wzór podany w objaśnieniach za luty 2025."""
    assert mikrorachunek.okres_przelewu(2025, 2) == "25M02"
    assert mikrorachunek.okres_przelewu(2026, 10) == "26M10"
    assert mikrorachunek.okres_przelewu(2026, 12) == "26M12"
    assert mikrorachunek.okres_przelewu(2000, 1) == "00M01"


@pytest.mark.parametrize("miesiac", [0, 13, -1])
def test_okres_przelewu_odrzuca_miesiac_spoza_roku(miesiac):
    with pytest.raises(ValueError, match="nie istnieje"):
        mikrorachunek.okres_przelewu(2026, miesiac)


def test_tytul_przelewu_miesiac_to_rrmmm_bez_znakow():
    tytul = mikrorachunek.tytul_przelewu(
        mikrorachunek.SYMBOL_ZALICZKA_PIT_LINIOWY, rok=2026, miesiac=10, nip="1111111111"
    )

    assert tytul == "PPL 26M10 / NIP 1111111111"


def test_tytul_przelewu_kwartal_to_rrkk_bez_znakow():
    tytul = mikrorachunek.tytul_przelewu(
        mikrorachunek.SYMBOL_VAT_KWARTALNY, rok=2026, kwartal=3, nip="1111111111"
    )

    assert tytul == "JPK-V7K 26K03 / NIP 1111111111"


@pytest.mark.parametrize("argumenty", [{}, {"miesiac": 8, "kwartal": 3}])
def test_tytul_przelewu_wymaga_dokladnie_jednego_okresu(argumenty):
    with pytest.raises(ValueError, match="dokładnie jednego okresu"):
        mikrorachunek.tytul_przelewu("JPK-V7M", rok=2026, nip="1111111111", **argumenty)


def test_tytul_zaliczki_kwartalnej_niesie_kwartal_za_koniec_kwartalu():
    """Kwartalna zaliczka PIT za marzec (koniec I kwartału) ma tytuł `26K01`, za grudzień `26K04`.
    Za miesiąc bez zaliczki kwartalnej tytuł zostaje miesięczny, a miesięczna zaliczka za marzec ma `26M03`."""
    assert mikrorachunek.tytul_zaliczki("PPL", rok=2026, miesiac=3, kwartalna=True, nip="1111111111") == (
        "PPL 26K01 / NIP 1111111111"
    )
    assert mikrorachunek.tytul_zaliczki("PIT", rok=2026, miesiac=12, kwartalna=True, nip="1111111111") == (
        "PIT 26K04 / NIP 1111111111"
    )
    assert mikrorachunek.tytul_zaliczki("PPL", rok=2026, miesiac=2, kwartalna=True, nip="1111111111") == (
        "PPL 26M02 / NIP 1111111111"
    )
    assert mikrorachunek.tytul_zaliczki("PPL", rok=2026, miesiac=3, kwartalna=False, nip="1111111111") == (
        "PPL 26M03 / NIP 1111111111"
    )
