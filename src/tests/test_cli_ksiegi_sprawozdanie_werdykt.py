"""Werdykt `ksiegi sprawozdanie`, gdy BILANS SIĘ DOMYKA, a wynik netto
nie zgadza się z saldami kont wynikowych.

Polecenie liczy werdykt z `Sprawozdanie.zgadza_sie`, czyli z OBU kontroli
naraz (`__main__.py`, `_polecenie_ksiegi_sprawozdanie`), i ma trzy
gałęzie: „zgadza się", „RÓŻNICA <kwota>" i trzecią — tę, w której aktywa
równają się pasywom, a rozjeżdża się sam wynik. Trzeciej nie mierzył
ŻADEN test, a to ona odpowiada na
najgorszy z trzech przypadków: sprawozdanie wygląda na domknięte, więc
nikt go nie sprawdza drugi raz.

Ten stan NIE jest osiągalny samymi zapisami w księgach. Przy poprawnym
mapowaniu obie kontrole są ze sobą związane algebraicznie: suma sald
wszystkich kont jest zerem, więc „aktywa = pasywa" zachodzi dokładnie
wtedy, gdy wynik z pozycji RZiS równa się wynikowi z sald. Rozspoić je
może wyłącznie PLIK MAPOWANIA konto → pozycja — i dokładnie to mówi
zdanie, które polecenie drukuje po werdykcie („albo plik mapowania
konto → pozycja jest niepełny"). Dlatego dowód jest tu podstawiony na
poziomie pliku, a nie funkcji: `sporzadz` czyta go swoim własnym
walidatorem (`wczytaj_mapowanie`), więc podstawiony plik przechodzi te
same kontrole nagłówka i wartości, co plik programu.

Księgi są PRAWDZIWE i zbilansowane (trzy dekrety, suma Wn = suma Ma),
a plik mapowania ma dwa odwrócone znaki dobrane tak, żeby bilans nadal
się domykał: konto 130 po stronie aktywów ze znakiem −1 i konto 700
jako KOSZT zamiast przychodu.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.ksiegi import sprawozdanie as ksiegi_sprawozdanie
from eliczydlo.uslugi import inicjacja
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)

#: Nagłówek pliku mapowania — kolejność kolumn jest częścią kontraktu
#: `wczytaj_mapowanie` i plik z inną kolejnością jest ODMAWIANY.
_NAGLOWEK = "czesc,pozycja,tytul,konta,strona,znak,wplyw"

#: Mapowanie dobrane tak, żeby BILANS SIĘ DOMYKAŁ, a wynik nie.
#:
#: Salda na 31.12.2027: 100 +500, 130 +1000, 200 +1000, 210 −500,
#: 800 −1000, obroty konta wynikowego 700 = −1000.
#:
#: aktywa  = 500 + (−1)·1000 + 1000            =   500
#: pasywa  = 1000 + 500 + wynik netto (−1000)  =   500
#: wynik netto z pozycji RZiS = 0 − 1000       = −1000
#: wynik z sald kont wynikowych = −(−1000)     = +1000
_MAPOWANIE_ROZSPOJONE = "\n".join(
    (
        _NAGLOWEK,
        "aktywa,A.I,Środki pieniężne,100,obie,1,",
        # Odwrócony znak — to jest pierwszy z dwóch defektów pliku.
        "aktywa,A.II,Rachunek bankowy,130,obie,-1,",
        "aktywa,A.III,Należności,200,obie,1,",
        "pasywa,B.I,Kapitał,800,obie,-1,",
        "pasywa,B.II,Zobowiązania,210,obie,-1,",
        # Konto przychodowe policzone jako KOSZT — drugi defekt.
        "rzis,C.I,Koszty działalności,700,obie,-1,koszt",
        "",
    )
)


@pytest.fixture
def spolka(tmp_path: Path) -> Path:
    """Spółka z okresem, planem kont, polityką i trzema zbilansowanymi
    dekretami — wszystko przez CLI, wzorem `test_cli_ksiegi_zamkniecie.py`."""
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
    assert main([
        "--config", str(plik), "ksiegi", "polityka", "ustal",
        "--od", _START.isoformat(),
        "--uchwala-data", "2026-12-15",
        "--uchwala", "Uchwała nr 1/2026 Zgromadzenia Wspólników",
        "--zalacznik", "5",
        "--wariant", "porownawczy",
        "--odroczony-podatek", "pominiety",
        "--amortyzacja-bilansowa", "wlasna",
        "--prog-istotnosci", "500,00",
        "--leasing", "podatkowy",
        "--przeplywy", "pominiety",
    ]) == 0
    assert main([
        "--config", str(plik), "ksiegi", "zatrudnienie", "--okres", "1",
        "--etaty", "3", "--oswiadczyl", "Testowy Kierownik", "--dzien", "2027-01-20",
    ]) == 0
    assert main([
        "--config", str(plik), "ksiegi", "bilans-otwarcia", "--okres", "1",
        "--pozycja", "130:Wn:1000,00", "--pozycja", "800:Ma:1000,00",
    ]) == 0
    assert main([
        "--config", str(plik), "ksiegi", "dekret", "ksieguj",
        "--data-operacji", "2027-03-10", "--data-ksiegowania", "2027-03-10",
        "--opis", "Sprzedaż usługi",
        "--pozycja", "200:Wn:1000,00", "--pozycja", "700:Ma:1000,00",
    ]) == 0
    assert main([
        "--config", str(plik), "ksiegi", "dekret", "ksieguj",
        "--data-operacji", "2027-04-05", "--data-ksiegowania", "2027-04-05",
        "--opis", "Wpłata do kasy",
        "--pozycja", "100:Wn:500,00", "--pozycja", "210:Ma:500,00",
    ]) == 0
    return plik


@pytest.fixture
def mapowanie_rozspojone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Podstawia plik mapowania pod DOMYŚLNIK `sporzadz`.

    Podstawiana jest sama ŚCIEŻKA, a nie funkcja czytająca — plik
    przechodzi więc pełną walidację `wczytaj_mapowanie` (nagłówek,
    dopuszczalne wartości `czesc`/`strona`/`znak`/`wplyw`, jeden tytuł na
    oznaczenie pozycji). Gdyby ktoś zmienił sygnaturę `sporzadz`,
    `setitem` podniesie `KeyError` zamiast po cichu mierzyć plik
    programu."""
    plik = tmp_path / "mapowanie-rozspojone.csv"
    plik.write_bytes(_MAPOWANIE_ROZSPOJONE.encode("utf-8"))
    domyslniki = ksiegi_sprawozdanie.sporzadz.__kwdefaults__
    assert domyslniki is not None, (
        "`sporzadz` straciło argumenty tylko-nazwane — podstawienie pliku "
        "mapowania nie miałoby gdzie zadziałać i test mierzyłby plik programu."
    )
    monkeypatch.setitem(domyslniki, "sciezka_mapowania", plik)
    return plik


def test_werdykt_gdy_bilans_sie_domyka_ale_wynik_nie(
    spolka: Path,
    mapowanie_rozspojone: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Kod wyjścia 1 i werdykt wymieniający OBIE liczby wyniku.

    Bez tej gałęzi wiersz kontroli kończyłby się napisem „RÓŻNICA 0,00" —
    zdaniem, które mówi „wszystko się zgadza" o sprawozdaniu, które się
    nie domyka."""
    kod = main([
        "--config", str(spolka), "ksiegi", "sprawozdanie", "--okres", "1",
    ])
    wyjscie = capsys.readouterr().out

    assert kod == 1
    assert "Kontrola — aktywa 500,00 / pasywa 500,00 — NIE ZGADZA SIĘ" in wyjscie
    assert "wynik netto -1000,00" in wyjscie
    assert "wyniku z sald kont wynikowych 1000,00" in wyjscie
    assert "RÓŻNICA" not in wyjscie
    assert "Sprawozdanie się NIE domyka." in wyjscie
    assert "plik mapowania konto → pozycja jest niepełny" in wyjscie


def test_pierwszy_okres_pokazuje_brak_roku_poprzedniego(
    spolka: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Pierwszy okres ksiąg nie ma roku porównawczego: wydruk mówi o tym
    wprost i nie drukuje kontroli roku poprzedniego."""
    kod = main([
        "--config", str(spolka), "ksiegi", "sprawozdanie", "--okres", "1",
    ])
    wyjscie = capsys.readouterr().out

    assert kod == 0
    assert "Rok poprzedni: brak" in wyjscie
    assert "Kontrola roku poprzedniego" not in wyjscie


def test_werdykt_zgadza_sie_na_tym_samym_zestawie_ksiag(
    spolka: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Para poprzedniego, na TYCH SAMYCH księgach i mapowaniu programu.

    Bez niej test wyżej dowodziłby tylko tego, że podstawiony plik psuje
    sprawozdanie — a nie tego, że księgi były zbilansowane, zanim go
    podstawiono."""
    kod = main([
        "--config", str(spolka), "ksiegi", "sprawozdanie", "--okres", "1",
    ])
    wyjscie = capsys.readouterr().out

    assert kod == 0
    assert "zgadza się" in wyjscie
    assert "Wynik netto: 1000,00" in wyjscie


def test_progi_cli_podaje_kategorie_zatrudnienie_i_pozycje(
    spolka: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Kategoria z progów (1000 zł aktywów, 1000 zł przychodów, 3 etaty) to mikro.
    Brak podpisu i sprawozdania z działalności to pozycje do zrobienia: program je wymienia,
    a nie zgaduje."""
    kod = main([
        "--config", str(spolka), "ksiegi", "progi", "--okres", "1",
    ])
    wyjscie = capsys.readouterr().out

    assert kod == 0
    assert "Kategoria jednostki: mikro" in wyjscie
    assert "zatrudnienie 3 (źródło: oswiadczenie)" in wyjscie
    assert "do zrobienia: podpis sprawozdania: brak" in wyjscie
