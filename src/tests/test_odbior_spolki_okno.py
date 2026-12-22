"""ODBIÓR SPÓŁKI PRZEZ OKNO — ta sama baza, którą przeszedł wiersz poleceń.

Mierzy to,  
czego nie pokrywa NA PRZEBIEGU przez wejście
właściciela.

## Dlaczego osobny plik, a nie kolejne testy obok tamtych

Przebieg przez wiersz poleceń (`test_odbior_spolki_end_to_end.py`) jest
offline i trwa kilkanaście sekund; przebieg przez okno podnosi Qt, wątek
bazy i pętlę zdarzeń. Zlepienie ich w jeden plik kazałoby każdemu
biegowi tamtych asercji płacić za start okna — a rozdzielenie kosztuje
tylko jedno: bazę trzeba zbudować drugi raz.

I to jest dokładnie ta cena, której NIE zapłacono: baza budowana jest tą
samą funkcją (`zbuduj_spolke_przez_wiersz_polecen`), tymi samymi
poleceniami, w tej samej kolejności. Gdyby okno dostało bazę zbudowaną
własnym kodem testu, dowodziłoby, że działa na bazie zrobionej pod okno
— a pytanie odbioru brzmi, czy okno widzi to samo, co zobaczył wiersz
poleceń.

## Co jest tu dowodem

Reguła twarda 3: `zapadka_okien_bledu` (ZERO okien komunikatu) i treść
odczytana z widgetów, a nie z usługi wołanej obok okna. Reguła twarda 4:
okno woła `gui.polecenia`, czyli te same funkcje `uslugi/**`, co
polecenia — więc terminy Pulpitu porównane są z terminami, które
wypisała Skrzynka W WIERSZU POLECEŃ. Rozjazd między nimi jest gorszy niż
brak jednego z ekranów: właściciel dostaje dwie odpowiedzi na jedno
pytanie i nie ma jak rozstrzygnąć, która jest prawdziwa.

MUTACJA-DOWOD (cele, każdy do zmierzenia osobno):
  1. `gui/screens/wyliczenia_miesiaca.py::_pokaz_wyliczenia` —
     przywrócenie rozpakowania trzech pozycji z dwuelementowej krotki
     spółki (`pit, skladka, vat = wyliczenia.pozycje`) czerwieni
     `test_okno_spolki_po_obiegu_pokazuje_zaliczke_cit_bez_okna_bledu`.
  2. `gui/screens/pulpit.py::pokaz_dane` — zaszycie napisu „Miesiące bez
     wpisów" zamiast rozgałęzienia czerwieni
     `test_pulpit_spolki_po_obiegu_nazywa_ksiege_i_widzi_miesiac_z_dekretem`.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.okno_glowne import KPIR, KSIEGI_HANDLOWE, OknoGlowne, cele_skrzynki
from eliczydlo.gui.screens.pulpit import EkranPulpit
from eliczydlo.gui.screens.wyliczenia_miesiaca import EkranWyliczeniaMiesiaca
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import KontekstPowloki, WatekBazy
from eliczydlo.uslugi import pulpit as uslugi_pulpit
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi.spolka_cywilna import FORMA_SPOLKI_CYWILNEJ
from tests.test_odbior_spolki_end_to_end import (
    PrzebiegCli,
    terminy_skrzynki_do_pulpitu,
    zbuduj_spolke_przez_wiersz_polecen,
)


@pytest.fixture(scope="module")
def spolka_po_obiegu(tmp_path_factory: pytest.TempPathFactory) -> PrzebiegCli:
    """Baza odbiorcza zbudowana TYMI SAMYMI poleceniami, co w przebiegu
    przez wiersz poleceń — jedna na cały moduł, bo żaden test tutaj jej
    nie zmienia."""
    return zbuduj_spolke_przez_wiersz_polecen(tmp_path_factory.mktemp("odbior-okno"))


def _watek(przebieg: PrzebiegCli) -> WatekBazy:
    cfg = core_config.wczytaj(sciezka_config=przebieg.plik_config)
    return WatekBazy(cfg, przebieg.sciezka_bazy)


def test_okno_spolki_po_obiegu_pokazuje_zaliczke_cit_bez_okna_bledu(
    qtbot, pomost_zadan, zapadka_okien_bledu, spolka_po_obiegu: PrzebiegCli
) -> None:
    """Punkt 5 „Listy dla ": `OknoGlowne(cfg_spolki)` → ekran
    Wyliczenia z OTWARTYM okresem → „Pokaż".

    Blocker: `_wyliczenia_miesiaca_ksiegi` zwraca
    spółce DWIE pozycje (CIT, VAT), a ekran rozpakowywał TRZY, więc każde
    dojście spółki do kroku 4 innego niż „Zablokowane" kończyło się
    `ValueError` w oknie. Fix rozgałęził `_pokaz_wyliczenia`, a
    test tamtej gałęzi stoi na bazie MINIMALNEJ (okres, plan kont,
    kartoteka, jeden dekret ręczny —
    `test_gui_odmowa_spolki.py::test_okno_spolki_z_okresem_pokazuje_zaliczke_cit_bez_okna_bledu`).

    Tutaj ta sama droga mierzona jest na bazie PO PEŁNYM OBIEGU: z
    fakturą sprzedaży wystawioną przez `faktury wystaw`, dekretem zakupu,
    odpisem amortyzacyjnym i domkniętym miesiącem. To jest różnica, którą
    wnosi: krok 4 liczy się tu z ksiąg, które przeszły cały łańcuch,
    a nie z jednego dekretu wstawionego pod test.

    Kwoty liczone RĘCZNIE z dokumentów fixture (wydruk CLI ani usługa nie są źródłem):

    CIT, dochód narastająco do miesiąca M, stawka 9% (art. 19 ust. 1 pkt 2 ustawy o CIT):
      przychód: faktura sprzedaży z dnia M, netto 1 000,00 zł (VAT 230,00 zł nie jest przychodem);
      koszt w księgach: odpis bilansowy 12 000,00 × 20% / 12 = 200,00 zł, zaksięgowany za luty;
      koszt podatkowy: KŚT 491 przekodowany na 487, stawka 30%: 12 000,00 × 30% / 12 = 300,00 zł
      za każdy miesiąc od lutego;
      korekta (art. 16a–16m ustawy o CIT): za luty 200,00 − 300,00 = −100,00 zł; raty bilansowe od marca
      nie są zaksięgowane, więc do korekty nie wchodzą;
      dochód od lutego: 1 000,00 − 200,00 − 100,00 = 700,00 zł, podatek 9% = 63,00 zł;
      styczeń: odpisu jeszcze nie ma, dochód 1 000,00 zł, podatek 9% = 90,00 zł.

    VAT (art. 86 ust. 1 i art. 87 ust. 2 ustawy o VAT):
      należny w miesiącu M: 23% × 1 000,00 = 230,00 zł (podstawa 1 000,00 zł);
      naliczony w styczniu: zakup netto 12 000,00 zł, VAT 2 760,00 zł, odliczenie pełne (środek trwały);
      od lutego P_39 = 2 760,00 zł (nadwyżka z stycznia przenosi się przez miesiące bez VAT); należny
      230,00 zł jest mniejszy od nadwyżki, więc do zapłaty 0,00 zł, a nadwyżka 2 530,00 zł idzie dalej;
      styczeń: P_39 = 0, naliczony 2 760,00 zł, należny 230,00 zł, do zapłaty 0,00 zł.

    Próg z art. 25 ust. 18 ustawy o CIT: podatek narastająco (63,00 zł od lutego, 90,00 zł w styczniu) nie
    przekracza 1000 zł i nie został wcześniej wpłacony, więc zaliczki nie ma: CIT 0,00 zł. Razem = CIT + VAT = 0,00 zł."""
    watek = _watek(spolka_po_obiegu)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        cfg = core_config.wczytaj(sciezka_config=spolka_po_obiegu.plik_config)
        stan = StanAplikacji(
            rok_domyslny=spolka_po_obiegu.rok, srodowisko_domyslne="test"
        )
        okno = OknoGlowne(cfg, watek, stan)
        qtbot.addWidget(okno)
        ekran = okno._ekran_wyliczenia_miesiaca
        assert isinstance(ekran, EkranWyliczeniaMiesiaca)

        ekran._pole_okres.setText(spolka_po_obiegu.okres)
        # Dwa zlecenia idą po sobie przez jedną, kolejkowaną FIFO obsługę
        # wątku bazy — czekamy NAZWANE na drugie, żeby asercje nie
        # czytały ekranu w połowie.
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=lambda id_p, _w: id_p == "wyliczenia_dane",
        ):
            ekran._przycisk_pokaz.click()

        assert not list(zapadka_okien_bledu), (
            "ekran Wyliczenia spółki po pełnym obiegu ma się policzyć BEZ "
            f"ani jednego okna komunikatu — zapadka złapała: "
            f"{list(zapadka_okien_bledu)}"
        )
        assert not zapadka_okien_bledu.statyczne, (
            f"i bez okien statycznych: {zapadka_okien_bledu.statyczne}"
        )

        wyliczenia = ekran._wyliczenia
        assert wyliczenia is not None
        assert [p.nazwa for p in wyliczenia.pozycje] == ["Zaliczka CIT", "VAT"]
        assert [k.title() for k in ekran._karty[:2]] == ["Zaliczka CIT", "VAT"]
        assert all(k.isVisibleTo(ekran) for k in ekran._karty[:2])
        # Oczekiwane kwoty z ręcznego rachunku w docstringu testu, nie z usługi CIT ani z wydruku CLI. Podatek
        # narastająco (63,00 zł, a w styczniu 90,00 zł) jest pod progiem 1000 zł z art. 25 ust. 18, więc zaliczka 0.
        oczekiwany_cit = Decimal("0.00")
        oczekiwany_vat = Decimal("0.00")
        cit, vat = wyliczenia.pozycje
        assert cit.kwota_tekst == f"{formatuj_kwote(oczekiwany_cit)} zł"
        assert cit.kwota == oczekiwany_cit
        assert vat.kwota_tekst == f"{formatuj_kwote(oczekiwany_vat)} zł"
        assert vat.kwota == oczekiwany_vat
        assert vat.podstawa == Decimal("1000.00")
        assert vat.odliczenia == Decimal("230.00")
        razem = oczekiwany_cit + oczekiwany_vat
        assert wyliczenia.razem == razem
        assert wyliczenia.razem_tekst == f"{formatuj_kwote(razem)} zł"
        # Trzeci slot SCHOWANY, nie pusty: puste miejsce po składce
        # zdrowotnej czytałoby się jak „program tego jeszcze nie policzył".
        assert not ekran._karty[2].isVisibleTo(ekran)
        assert "Składka zdrowotna" not in [k.title() for k in ekran._karty[:2]]

        nie_dotyczy = ekran._etykieta_nie_dotyczy.text()
        assert ekran._etykieta_nie_dotyczy.isVisibleTo(ekran)
        assert "Składka zdrowotna — nie dotyczy spółki z o.o." in nie_dotyczy
        assert "PIT-36L — nie dotyczy spółki z o.o." in nie_dotyczy
    finally:
        watek.zatrzymaj()
        watek.wait()


def _dane_pulpitu(qtbot, pomost_zadan, przebieg: PrzebiegCli):
    """Dane Pulpitu przez ADAPTER OKNA i wątek bazy, nie przez usługę
    wołaną wprost — inaczej test omijałby dokładnie tę warstwę, w której
    mieszkał (`dane_pulpitu` pytające o `rodzaj_ksiegi`
    configu zamiast o `prowadzi_ksiegi_handlowe`)."""
    watek = _watek(przebieg)
    pomost_zadan.sledz(watek)
    cfg = core_config.wczytaj(sciezka_config=przebieg.plik_config)
    watek.ustaw_powloke(KontekstPowloki(cfg.firma_nip))
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        with pomost_zadan.czekaj_na(qtbot, "pulpit", timeout=10000) as blok:
            watek.wykonaj("pulpit", polecenia.pobierz_dane_pulpitu, przebieg.rok)
        _id, dane = blok.args
    finally:
        watek.zatrzymaj()
        watek.wait()
    return dane


def test_pulpit_spolki_po_obiegu_nazywa_ksiege_i_widzi_miesiac_z_dekretem(
    qtbot, pomost_zadan, zapadka_okien_bledu, spolka_po_obiegu: PrzebiegCli, monkeypatch
) -> None:
    """Punkt 6 „Listy dla ", pierwsza połowa: Pulpit spółki PO obiegu.

    Dwie rzeczy naraz, bo każda z osobna przechodziłaby z błędnego
    powodu. Nagłówek „Miesiące bez dekretów" mierzony na bazie, w której
    lista luk jest NIEPUSTA — na pustej liście napis nagłówka nikogo nie
    myli, bo nie ma nad czym stać. A miesiąc z dekretem sprawdzany jest
    przez NIEOBECNOŚĆ na liście luk: gdyby `uslugi.pulpit` liczyła
    spółce miesiące z `kpir_wpis` (tabeli, do której tor ksiąg nie pisze
    i pisać nie ma), miesiąc pełen dekretów wyszedłby jako luka."""
    # Dzień pulpitu podstawiony przez `uslugi.pulpit._dzis`, a nie zegar. Od stycznia do marca pulpit nie ma
    # luk do wskazania (styczeń i luty mają dekrety), więc dzień musi być w kwietniu albo później.
    dzis = date(spolka_po_obiegu.rok, 6, 30)
    monkeypatch.setattr(uslugi_pulpit, "_dzis", lambda: dzis)
    dane = _dane_pulpitu(qtbot, pomost_zadan, spolka_po_obiegu)

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)
    ekran.pokaz_dane(dane)

    assert ekran._naglowek_bez_wpisow.text() == "Miesiące bez dekretów"
    luki = [
        ekran._lista_luki.item(i).text() for i in range(ekran._lista_luki.count())
    ]
    # Dekrety roku: zakup (styczeń), odpis (luty) i faktura sprzedaży (miesiąc `spolka_po_obiegu.okres`, czyli
    # dzisiejszy). Luki to każdy miesiąc od stycznia do dnia pulpitu bez tych miesięcy, zbiór policzony ręcznie.
    miesiac_sprzedazy = int(spolka_po_obiegu.okres[5:7])
    oczekiwane = tuple(
        f"{spolka_po_obiegu.rok}-{m:02d}"
        for m in range(1, dzis.month + 1)
        if m not in {1, 2, miesiac_sprzedazy}
    )
    assert oczekiwane, "przy tej dacie luki muszą istnieć, inaczej test nic nie mierzy"
    assert dane.miesiace_bez_wpisow == oczekiwane
    assert luki == list(oczekiwane)
    assert spolka_po_obiegu.okres not in luki, (
        f"miesiąc {spolka_po_obiegu.okres} ma dekret faktury sprzedaży, a "
        f"Pulpit wymienia go wśród miesięcy bez dekretów: {luki}"
    )
    assert not list(zapadka_okien_bledu)


def test_pulpit_spolki_niesie_te_same_terminy_co_skrzynka_z_wiersza_polecen(
    qtbot, pomost_zadan, spolka_po_obiegu: PrzebiegCli
) -> None:
    """Punkt 6 „Listy dla ", druga połowa: terminy Pulpitu = terminy
    Skrzynki.

    Porównanie idzie między DWIEMA DROGAMI — Pulpit czytany z widgetu
    okna, Skrzynka z wydruku `rozliczenie skrzynka` na tej samej bazie —
    a nie między dwoma wywołaniami tej samej funkcji. To jest reguła
    twarda 4 zmierzona od strony skutku: obie drogi mają jedno źródło
    terminów,
    więc rozjazd jest defektem okna albo powłoki, nie „dwiema
    interpretacjami".

    Porównywane są DATY, nie napisy: Pulpit pisze je w ISO, Skrzynka w
    `DD.MM.RRRR` albo etykietą „Dziś”/„Jutro” (przeliczaną na dzień wydruku), więc równość napisów nie dałaby się zapisać, a równość
    długości list przechodziłaby dla dwóch różnych terminów."""
    dane = _dane_pulpitu(qtbot, pomost_zadan, spolka_po_obiegu)

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)
    ekran.pokaz_dane(dane)

    terminy_okna = {
        date.fromisoformat(
            ekran._lista_terminy.item(i).text().split(" — ", 1)[0]
        )
        for i in range(ekran._lista_terminy.count())
    }
    skrzynka = spolka_po_obiegu.ogniwo("rozliczenie skrzynka").wyjscie
    terminy_skrzynki = terminy_skrzynki_do_pulpitu(skrzynka, spolka_po_obiegu.dzis)

    assert terminy_okna, "Pulpit spółki w oknie nie pokazał ani jednego terminu"
    # Równość dwóch pustych zbiorów nic nie dowodzi, więc Skrzynka też musi mieć termin.
    assert terminy_skrzynki, f"Skrzynka spółki bez ani jednego terminu:\n{skrzynka}"
    assert terminy_okna == terminy_skrzynki, (
        "Pulpit w oknie i Skrzynka w wierszu poleceń pokazują RÓŻNE terminy "
        f"— okno {sorted(terminy_okna)}, Skrzynka {sorted(terminy_skrzynki)}"
    )


def test_wynagrodzenie_platnika_prowadzi_do_panelu_dra_rca_osobno_dla_jdg_i_spolki() -> None:
    """Pozycja „Wynagrodzenie płatnika” w Skrzynce ma przycisk „Przejdź do ekranu”, który prowadzi do panelu
    DRA i RCA, tam gdzie jest przycisk „Oznacz wynagrodzenie jako ujête ręcznie”. JDG ma panel na Podatkach, spółka
    na Płacach (`dra_rca_platnika`). Okno czyta tę mapę z `cele_skrzynki`; stronę pilnuje lustro w
    `web/trasy/skrzynka.py` (test AST w `test_web_skrzynka_historia.py`)."""

    class _Wynik:
        def fetchall(self) -> list[tuple[str, str, str]]:
            return [("2026-12", "0.35", "miesiąc zamknięty")]

    class _Polaczenie:
        def execute(self, *_argumenty: object) -> _Wynik:
            return _Wynik()

    (pozycja,) = uslugi_skrzynka._pozycje_wynagrodzenia_platnika_nieujetego(_Polaczenie())
    cel = pozycja.cel_nawigacji

    assert cele_skrzynki(KPIR, "jdg")[cel] == "podatki"
    assert cele_skrzynki(KPIR, FORMA_SPOLKI_CYWILNEJ)[cel] == "dra_rca_platnika"
    assert cele_skrzynki(KSIEGI_HANDLOWE, "sp_zoo")[cel] == "dra_rca_platnika"
