"""Bilans i RZiS: mapowanie jako dane, kontrola aktywa = pasywa, wydruk.

Zakres: „Mapowanie konto → pozycja
sprawozdania jako dane. Bilans i RZiS z kontrolą aktywa = pasywa.
Wydruk do `20_BIEZACE/`."

Cztery rzeczy, których pilnują testy tego pliku:

* **Aktywa = pasywa, na liczbach policzalnych w głowie.** Scenariusz jest
  celowo mały: pięć kont bilansowych i dwa wynikowe, wynik 600 zł.
  Sprawdzenie samej równości sum przeszłoby na pustych księgach, więc
  test sprawdza też KONKRETNE pozycje.
* **Sprawozdanie jest identyczne przed zamknięciem i po nim.** To jest
  własność, na której stoi rozstrzygnięcie „pomijamy dekret
  przeksięgowania wyniku": bez niego bilans próbny i bilans byłyby
  dwoma różnymi dokumentami z tych samych ksiąg.
* **Konto spoza mapowania jest ODMOWĄ, nie zerem.** Niekompletne
  mapowanie daje dokument, który wygląda poprawnie.
* **Wariant bierze się z polityki rachunkowości, nie z argumentu.**
  Załącznik, którego uchwały nie ma, nie ma jak zostać wybrany
  domyślnie.
"""

from __future__ import annotations

import csv
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.bledy import KsiegiError
from eliczydlo.core import config as core_config, db
from eliczydlo.ksiegi import plan_kont as ksiegi_plan_kont
from eliczydlo.ksiegi import sprawozdanie as ksiegi_sprawozdanie
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy
from tests.test_ksiegi_sprawozdanie_zal5 import cfg_spolki

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)

_KAPITAL = Decimal("5000.00")
_SPRZEDAZ_NETTO = Decimal("1000.00")
_SPRZEDAZ_VAT = Decimal("230.00")
_SPRZEDAZ_BRUTTO = Decimal("1230.00")
_USLUGA_NETTO = Decimal("400.00")
_USLUGA_VAT = Decimal("92.00")
_USLUGA_BRUTTO = Decimal("492.00")
_WYNIK = _SPRZEDAZ_NETTO - _USLUGA_NETTO
#: 130 (5000 + 1230) + 222 (92). Liczba wypisana wprost, żeby test nie
#: liczył tego samego wzorem, którym liczy kod.
_SUMA_BILANSOWA = Decimal("6322.00")


@pytest.fixture
def spolka(tmp_path: Path):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_START,
        uchwala_data=date(2026, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    # Załącznik nr 5 wymaga zatrudnienia do progów; kartoteka tej spółki nie ma umów o pracę.
    uslugi_ksiegi.zapisz_zatrudnienie(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        zatrudnienie=Decimal("3"),
        oswiadczyl="Testowy Kierownik",
        dzien=date(2027, 1, 20),
    )
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        pozycje=[
            uslugi_ksiegi.PozycjaBilansuOtwarcia(
                konto_numer="130", strona="Wn", kwota=_KAPITAL
            ),
            uslugi_ksiegi.PozycjaBilansuOtwarcia(
                konto_numer="800", strona="Ma", kwota=_KAPITAL
            ),
        ],
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2027, 3, 10),
        data_zaksiegowania=date(2027, 3, 10),
        opis="Faktura sprzedaży 1/2027",
        pozycje=[
            PozycjaDekretu(konto_numer="200", strona="Wn", kwota=_SPRZEDAZ_BRUTTO),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=_SPRZEDAZ_NETTO),
            PozycjaDekretu(konto_numer="221", strona="Ma", kwota=_SPRZEDAZ_VAT),
        ],
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2027, 4, 5),
        data_zaksiegowania=date(2027, 4, 5),
        opis="Faktura zakupu — usługa obca",
        pozycje=[
            PozycjaDekretu(konto_numer="402", strona="Wn", kwota=_USLUGA_NETTO),
            PozycjaDekretu(konto_numer="222", strona="Wn", kwota=_USLUGA_VAT),
            PozycjaDekretu(konto_numer="210", strona="Ma", kwota=_USLUGA_BRUTTO),
        ],
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2027, 5, 20),
        data_zaksiegowania=date(2027, 5, 20),
        opis="Wpłata odbiorcy",
        pozycje=[
            PozycjaDekretu(konto_numer="130", strona="Wn", kwota=_SPRZEDAZ_BRUTTO),
            PozycjaDekretu(konto_numer="200", strona="Ma", kwota=_SPRZEDAZ_BRUTTO),
        ],
    )
    yield conn, okres_id
    conn.close()


def _pozycja(wiersze, oznaczenie: str) -> Decimal:
    return next(w.kwota for w in wiersze if w.pozycja == oznaczenie)


def test_bilans_domyka_sie_i_pokazuje_wynik_z_rzis(spolka, tmp_path: Path) -> None:
    """SEDNO. Aktywa = pasywa, a wynik netto wchodzi do pasywów z
    rachunku zysków i strat, nie z salda konta.

    Konkretne pozycje, nie tylko równość sum: równość sum przechodzi na
    pustych księgach i na księgach, w których dwie kwoty przeskoczyły
    między pozycjami.

    MUTACJA-DOWOD: celem jest gałąź rozdziału stron w
    `ksiegi.sprawozdanie.ReguleMapowania.obejmuje` — `(self.strona ==
    "Wn") == (saldo_groszy > 0)`. Odwrócenie porównania na `!=` posyła
    salda kont dwustronnych (200, 210, 221, 222) na przeciwną stronę
    bilansu i ten test czerwienieje. Zmierzone: mutacja
    wywala 5 testów, w tym wszystkie budujące realny bilans."""
    conn, okres_id = spolka
    sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_id)
    sprawozdanie.sprawdz()

    assert sprawozdanie.zalacznik == "5"
    assert sprawozdanie.wariant_rzis == "porownawczy"
    assert sprawozdanie.suma_aktywow == _SUMA_BILANSOWA
    assert sprawozdanie.suma_pasywow == _SUMA_BILANSOWA

    # Aktywa: rachunek bieżący i VAT naliczony.
    assert _pozycja(sprawozdanie.aktywa, "B.III") == _KAPITAL + _SPRZEDAZ_BRUTTO
    assert _pozycja(sprawozdanie.aktywa, "B.II") == _USLUGA_VAT
    # Należność odbiorcy została zapłacona: w jedynym roku okresu saldo
    # wynosi zero, a pozycja zerowa znika (art. 50 ust. 3), więc wiersza
    # B.I nie ma. Brak roku poprzedniego liczy się przy tym jak zero.
    assert "B.I" not in [w.pozycja for w in sprawozdanie.aktywa]

    # Pasywa: kapitał, zobowiązanie wobec dostawcy razem z VAT-em
    # należnym, i wynik.
    assert _pozycja(sprawozdanie.pasywa, "A.I") == _KAPITAL
    assert (
        _pozycja(sprawozdanie.pasywa, "B.III") == _USLUGA_BRUTTO + _SPRZEDAZ_VAT
    )
    assert _pozycja(sprawozdanie.pasywa, "A.VI") == _WYNIK

    # RZiS w wariancie porównawczym: przychód ze sprzedaży i usługi obce.
    assert _pozycja(sprawozdanie.rzis, "A.I") == _SPRZEDAZ_NETTO
    assert _pozycja(sprawozdanie.rzis, "B.III") == _USLUGA_NETTO
    assert sprawozdanie.wynik_netto == _WYNIK
    assert sprawozdanie.wynik_z_sald == _WYNIK


def test_sprawozdanie_jest_takie_samo_przed_zamknieciem_i_po_nim(spolka, tmp_path: Path) -> None:
    """SEDNO ROZSTRZYGNIĘCIA o pomijaniu dekretu przeksięgowania wyniku.

    Przed zamknięciem wynik siedzi na kontach wynikowych, po zamknięciu
    na koncie 860 — a dokument ma być ten sam. Gdyby nie pominięcie,
    bilans po zamknięciu liczyłby wynik dwa razy (raz z RZiS, raz z
    salda 860) albo zero razy.

    MUTACJA-DOWOD: drugim celem tej samej gałęzi `obejmuje` jest
    ten test — porównuje sprawozdania przed i po zamknięciu, więc łapie
    też rozjazd, którego pojedynczy odczyt by nie pokazał."""
    conn, okres_id = spolka
    przed = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_id)

    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_id
    )
    po = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_id)
    po.sprawdz()

    assert po.aktywa == przed.aktywa
    assert po.pasywa == przed.pasywa
    assert po.rzis == przed.rzis
    assert po.wynik_netto == przed.wynik_netto


def test_konto_spoza_mapowania_jest_odmowa_a_nie_zerem(spolka, tmp_path: Path) -> None:
    """Niekompletne mapowanie daje dokument, który wygląda poprawnie —
    dlatego brak pozycji jest odmową, nie pominięciem.

    Konto 015 nie występuje w `sprawozdanie_zal5.csv`; jest bilansowe,
    więc jego saldo musiałoby gdzieś wejść."""
    conn, okres_id = spolka
    kontekst = kontekst_testowy("konto poza mapowaniem")
    uslugi_ksiegi.dodaj_konto(
        conn,
        kontekst=kontekst,
        numer="015",
        nazwa="Konto spoza mapowania",
        rodzaj="bilansowe",
        typ_salda="dwustronne",
        obowiazuje_od=_START,
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2027, 6, 1),
        data_zaksiegowania=date(2027, 6, 1),
        opis="Operacja na koncie spoza mapowania",
        pozycje=[
            PozycjaDekretu(konto_numer="015", strona="Wn", kwota=Decimal("10.00")),
            PozycjaDekretu(konto_numer="130", strona="Ma", kwota=Decimal("10.00")),
        ],
    )
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_id)
    assert blad.value.kod == "ksiegi.sprawozdanie_niepelne"
    assert "015" in str(blad.value)

    # Konto wskazane jako „tak jak 020” idzie do wartości niematerialnych (A.I) z całą kwotą 10 zł.
    uslugi_ksiegi.ustaw_konto_sprawozdania(conn, kontekst=kontekst, numer="015", jak="020")
    spr = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_id)
    assert _pozycja(spr.aktywa, "A.I") == Decimal("10.00")
    assert spr.zgadza_sie


@pytest.mark.parametrize(
    "numer, rodzaj, jak, fragment",
    [
        ("410", "wynikowe", "020", "tego samego rodzaju"),
        ("410", "wynikowe", "999", "nie ma pozycji"),
        ("092", "pozabilansowe", "010", "pozabilansowe"),
        ("402", None, "409", "planu wzorcowego"),
    ],
)
def test_przypisanie_konta_do_sprawozdania_odmawia_blednego_wzoru(spolka, numer, rodzaj, jak, fragment) -> None:
    conn, _okres_id = spolka
    kontekst = kontekst_testowy("konto w sprawozdaniu")
    if rodzaj is not None:
        uslugi_ksiegi.dodaj_konto(
            conn,
            kontekst=kontekst,
            numer=numer,
            nazwa="Konto własne",
            rodzaj=rodzaj,
            typ_salda="dwustronne",
            obowiazuje_od=_START,
        )
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.ustaw_konto_sprawozdania(conn, kontekst=kontekst, numer=numer, jak=jak)
    assert blad.value.kod == "ksiegi.mapowanie_niepoprawne"
    assert fragment in str(blad.value)
    assert conn.execute("SELECT count(*) FROM konto WHERE sprawozdanie_jak IS NOT NULL").fetchone()[0] == 0


def test_wariant_bierze_sie_z_polityki_a_nie_z_argumentu(spolka, tmp_path: Path) -> None:
    """Załącznik nr 1 nie ma w programie pliku mapowania —
    i program o tym MÓWI, zamiast policzyć sprawozdanie w wariancie,
    którego uchwała nie obejmuje."""
    conn, okres_id = spolka
    okres_2028 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_testowy("okres 2028"),
        nazwa="2028",
        data_od=date(2028, 1, 1),
        data_do=date(2028, 12, 31),
    )
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("zmiana polityki"),
        obowiazuje_od=date(2028, 1, 1),
        uchwala_data=date(2027, 12, 10),
        uchwala_oznaczenie="Uchwała nr 2/2027",
        zalacznik_sprawozdania="1",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    with pytest.raises(KsiegiError) as exc:
        uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2028)
    assert exc.value.kod == "ksiegi.wariant_bez_mapowania"

    # …a sprawozdanie na dzień, w którym obowiązywała jeszcze polityka
    # z załącznikiem nr 5, powstaje bez oporu. To jest cała treść
    # wersjonowania datą: okres liczy się regułami, które wtedy
    # obowiązywały.
    uslugi_ksiegi.sprawozdanie(
        cfg_spolki(tmp_path), conn, okres_id=okres_id, na_dzien=date(2027, 6, 30)
    ).sprawdz()


def test_wydruk_sprawozdania_ląduje_w_20_biezace(spolka, tmp_path: Path) -> None:
    """Bilans i RZiS są dokumentem roku, więc idą tam, gdzie JPK i
    deklaracje — nie do `dane/eksport/` obok zrzutów roboczych."""
    conn, okres_id = spolka
    cfg = core_config.wczytaj(sciezka_config=tmp_path / "spolka" / "config.toml")
    sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_id)

    plik = uslugi_ksiegi.eksportuj_sprawozdanie(
        cfg, conn, sprawozdanie, kontekst=kontekst_testowy(
            "wydruk sprawozdania"
        )
    )

    assert plik.parent.name == "sprawozdanie"
    assert plik.parent.parent.name == "2027"
    assert plik.parent.parent.parent.name == "20_BIEZACE"
    assert plik.name == "sprawozdanie-zal5-2027-01-01_2027-12-31.csv"

    with plik.open("r", encoding="utf-8", newline="") as f:
        wiersze = list(csv.reader(f))
    assert wiersze[0] == ["czesc", "pozycja", "tytul", "kwota", "kwota_poprzedni"]
    sumy = {w[0]: w[3] for w in wiersze if w[1] == "RAZEM"}
    assert sumy["aktywa"] == sumy["pasywa"] == "6322.00"
    wynik_wiersz = next(w for w in wiersze if w[1] == "WYNIK")
    assert wynik_wiersz[3] == "600.00"


def test_mapowanie_z_bledem_odbija_sie_przy_wczytaniu(tmp_path: Path) -> None:
    """Plik mapowania jest DANĄ podmienialną przez właściciela, więc jego
    błąd ma paść przy wczytaniu — nie przy pierwszej rozbieżnej sumie,
    gdzie już nie widać, który wiersz go spowodował."""
    sciezka = tmp_path / "mapowanie.csv"
    sciezka.write_text(
        "czesc,pozycja,tytul,konta,strona,znak,wplyw\n"
        "aktywa,A.I,Wartości niematerialne,020,Wn,2,\n",
        encoding="utf-8",
    )
    with pytest.raises(KsiegiError) as blad:
        ksiegi_sprawozdanie.wczytaj_mapowanie(sciezka)
    assert blad.value.kod == "ksiegi.mapowanie_niepoprawne"
    assert "znak" in str(blad.value)


def test_mapowanie_dostarczone_z_programem_jest_spojne(spolka) -> None:
    """Plik `sprawozdanie_zal5.csv` wchodzi do koła (`pyproject.toml`) i
    jest jedynym mapowaniem, jakie program ma. Jego niespójność byłaby
    awarią u właściciela, nie u dewelopera.

    Konta idą z bazy po zasiewie planu i migracjach, a nie z listy wpisanej
    ręcznie, więc konto dodane nową migracją przechodzi tę samą kontrolę bez
    edycji testu. Dla każdego konta bilansowego (aktywa i pasywa) i wynikowego
    (rzis) oraz dla każdego salda dopuszczalnego typem konta (Wn: +100 gr,
    Ma: -100 gr) wymagana jest DOKŁADNIE jedna reguła. Zero reguł to konto,
    którego sprawozdanie nie ma gdzie wpisać; dwie to kwota wpisana dwa razy.
    """
    conn, _ = spolka
    reguly = ksiegi_sprawozdanie.wczytaj_mapowanie()
    assert {r.czesc for r in reguly} == {"aktywa", "pasywa", "rzis"}
    for regula in reguly:
        if regula.czesc == "rzis":
            assert regula.wplyw in ("przychod", "koszt")
        else:
            assert regula.wplyw is None

    konta = conn.execute(
        "SELECT numer, rodzaj, typ_salda FROM konto "
        "WHERE rodzaj IN ('bilansowe', 'wynikowe') ORDER BY numer"
    ).fetchall()
    assert {rodzaj for _, rodzaj, _ in konta} == {"bilansowe", "wynikowe"}
    for numer, rodzaj, typ_salda in konta:
        czesci = ("rzis",) if rodzaj == "wynikowe" else ("aktywa", "pasywa")
        salda = {"Wn": (100,), "Ma": (-100,), "dwustronne": (100, -100)}[typ_salda]
        for saldo in salda:
            pasujace = [r.pozycja for r in reguly if r.czesc in czesci and r.obejmuje(numer, saldo)]
            assert len(pasujace) == 1, (
                f"konto {numer} ({rodzaj}, saldo {saldo:+d} gr) ma {len(pasujace)} reguł: {pasujace}"
            )


def test_kazde_konto_planu_ma_regule_dla_kazdej_dopuszczonej_strony() -> None:
    """Każde konto bilansowe i wynikowe z planu wzorcowego ma DOKŁADNIE jedną regułę dla każdej strony,
    którą dopuszcza jego typ salda: `dwustronne` to Wn i Ma, `Wn` albo `Ma` to jedna. Reguła `obie`
    liczy się za obie strony. Poprzedni test sprawdzał tylko części i wpływ, więc brak zaliczek
    otrzymanych (konto 201 `Ma`, pasywa B.III) przechodził. Przed poprawką 201 ma zero reguł Ma (oczekiwana jedna)."""
    reguly = ksiegi_sprawozdanie.wczytaj_mapowanie()
    with ksiegi_plan_kont.SEED_DOMYSLNY.open("r", encoding="utf-8", newline="") as f:
        plan = [w for w in csv.reader(f) if w and w[0].isdigit()]
    strony_wg_typu = {"Wn": ("Wn",), "Ma": ("Ma",), "dwustronne": ("Wn", "Ma")}
    for wiersz in plan:
        konto, rodzaj, typ = wiersz[0], wiersz[2], wiersz[3]
        if rodzaj not in ("bilansowe", "wynikowe"):
            continue
        for strona in strony_wg_typu[typ]:
            pasujace = [r for r in reguly if konto in r.konta and r.strona in (strona, "obie")]
            assert len(pasujace) == 1, (konto, strona, len(pasujace))


def test_wydruk_sprawozdania_zostawia_slad_a_nadpisanie_jest_widoczne(
    spolka, tmp_path: Path
) -> None:
    """MUTACJA-DOWOD: plik idzie w tryb `"w"`,
    czyli MILCZĄCO nadpisuje poprzedni wydruk tego samego okresu.

    Bilans wydrukowany po raz drugi jest INNYM dokumentem niż pierwszy, a
    bez wpisu `sprawozdanie_eksport` w `dziennik_zdarzen` nie zostawał po
    tym żaden ślad — na pytanie „czy plik w 20_BIEZACE to ta wersja,
    którą wysłano” program nie miał czym odpowiedzieć.

    Mierzone SELECT-em, dwa biegi: pierwszy zostawia wpis bez
    `dane_przed` (pliku nie było), drugi — z `dane_przed` i z
    `"nadpisanie": true`. Usunięcie `core_dziennik.zapisz` z
    `uslugi.ksiegi.eksportuj_sprawozdanie` czerwieni ten test i żaden
    inny."""
    conn, okres_id = spolka
    cfg = core_config.wczytaj(sciezka_config=tmp_path / "spolka" / "config.toml")
    sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_id)

    plik = uslugi_ksiegi.eksportuj_sprawozdanie(
        cfg, conn, sprawozdanie, kontekst=kontekst_testowy("wydruk pierwszy")
    )
    assert plik.is_file()

    wpisy = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'sprawozdanie_eksport' ORDER BY id"
    ).fetchall()
    assert len(wpisy) == 1, "pierwszy wydruk nie zostawił śladu w dzienniku"
    assert wpisy[0][0] is None, "pliku nie było, a ślad twierdzi, że coś nadpisał"
    # `dane_po` to JSON — porównanie po `str` mierzyłoby ucieczki
    # ukośników z serializacji, a nie treść śladu.
    dane_po = json.loads(wpisy[0][1])
    assert dane_po["sciezka"] == str(plik)
    assert dane_po["na_dzien"] == sprawozdanie.na_dzien.isoformat()
    assert dane_po["zgadza_sie"] is sprawozdanie.zgadza_sie
    assert dane_po["nadpisanie"] is False

    uslugi_ksiegi.eksportuj_sprawozdanie(
        cfg, conn, sprawozdanie, kontekst=kontekst_testowy("wydruk drugi")
    )

    wpisy = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'sprawozdanie_eksport' ORDER BY id"
    ).fetchall()
    assert len(wpisy) == 2
    assert wpisy[1][0] is not None, (
        "drugi wydruk nadpisał istniejący plik, a ślad tego nie odnotował"
    )
    dane_przed = json.loads(wpisy[1][0])
    assert dane_przed["sciezka"] == str(plik)
    assert dane_przed["rozmiar_bajtow"] > 0
    assert json.loads(wpisy[1][1])["nadpisanie"] is True


def _regula_130_wn() -> ksiegi_sprawozdanie.ReguleMapowania:
    return ksiegi_sprawozdanie.ReguleMapowania(
        czesc="aktywa",
        pozycja="B.II",
        tytul="Należności",
        konta=("130",),
        strona="Wn",
        znak=1,
        wplyw=None,
    )


def test_saldo_po_zlej_stronie_konta_wzorcowego_kaze_poprawic_zapisy() -> None:
    """Konto 130 w mapowaniu bierze tylko saldo Wn. Saldo Ma 100 zł (-10000 gr) nie ma pozycji, a konto
    jest już w planie wzorcowym: przypisanie nic by nie dało, więc komunikat każe poprawić zapisy."""
    with pytest.raises(KsiegiError) as blad:
        ksiegi_sprawozdanie._dopasuj(
            (_regula_130_wn(),), konto="130", wartosc_groszy=-10000, czesci=("aktywa", "pasywa")
        )
    assert blad.value.kod == "ksiegi.sprawozdanie_niepelne"
    assert "popraw zapisy" in str(blad.value)
    assert "Wskaż" not in str(blad.value)


def test_konto_bez_pozycji_w_mapowaniu_kaze_je_przypisac() -> None:
    """Konto 201 nie ma żadnej reguły: tu właśnie przypisanie do konta wzorcowego jest poprawną drogą."""
    with pytest.raises(KsiegiError) as blad:
        ksiegi_sprawozdanie._dopasuj(
            (_regula_130_wn(),), konto="201", wartosc_groszy=-10000, czesci=("aktywa", "pasywa")
        )
    assert blad.value.kod == "ksiegi.sprawozdanie_niepelne"
    assert "Wskaż" in str(blad.value)
    assert "popraw zapisy" not in str(blad.value)
