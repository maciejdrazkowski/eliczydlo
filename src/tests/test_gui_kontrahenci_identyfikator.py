"""Ekran Kontrahenci, „Do zapłaty”: identyfikator zbiorczy KSeF dla zaznaczonych faktur jednego dostawcy.

Okno nie liczy zestawu sam. Test woła prawdziwą metodę `_generuj_identyfikator` na atrapie z prawdziwą
tabelą Qt i sprawdza, co trafia do zlecenia: odmowa przy dwóch dostawcach kończy się komunikatem i
brakiem zlecenia, a zgodne zaznaczenie zleca `wykonaj_ksef_identyfikator_zbiorczy` z identyfikatorami
faktur (nie z tekstu w komórkach)."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QItemSelectionModel
from PySide6.QtWidgets import QAbstractItemView, QLabel, QMessageBox, QTableWidget

import eliczydlo.gui.screens.kontrahenci as ekran_kontrahentow
from eliczydlo.bank.dopasowanie import Obowiazek108g
from eliczydlo.gui.screens.kontrahenci import EkranKontrahenci
from eliczydlo.gui.watek_zdalny import Potwierdzone
from eliczydlo.uslugi.kontrahenci import FakturaDoSprawdzenia, PlatnoscDoZaplaty


def _platnosc(faktura_id: int, numer: str, nip: str) -> PlatnoscDoZaplaty:
    faktura = FakturaDoSprawdzenia(
        faktura_zakupu_id=faktura_id,
        waluta="PLN",
        numer_faktury=numer,
        sprzedawca_nip=nip,
        sprzedawca_nazwa="Dostawca testowy",
        brutto=Decimal("24600.00"),
        data_wystawienia="2027-03-02",
        brutto_pln=Decimal("24600.00"),
        nr_ksef=f"KSEF-{numer}",
    )
    return PlatnoscDoZaplaty(
        faktura=faktura,
        tytul_przelewu=None,
        komunikat_mpp=None,
        obowiazek_108g=Obowiazek108g(stan="tak", powod="nabywca i dostawca są czynnymi podatnikami VAT"),
    )


@pytest.fixture(params=[False, True], ids=["lokalny", "zdalny"])
def okno(qtbot, request):
    tabela = QTableWidget(0, 8)
    tabela.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    qtbot.addWidget(tabela)
    wyslane: list[tuple[tuple, dict]] = []
    atrapa = SimpleNamespace(
        _pozycje_do_zaplaty=[],
        _platnosci_do_zaplaty=[],
        _tabela_do_zaplaty=tabela,
        _werdykt_kosztu=QLabel(),
        _werdykt_do_zaplaty=QLabel(),
        _etykieta_zbiorcze=QLabel(),
        # Okno bierze środowisko z wyboru na pasku (StanAplikacji), nie z configu. Config wskazuje "test",
        # wybór użytkownika to "prod", więc zlecenie ma pójść na "prod".
        _stan=SimpleNamespace(ksef_srodowisko="prod"),
        _kontekst=SimpleNamespace(wyslij=lambda *a, **k: wyslane.append((a, k))),
        _watek=SimpleNamespace(tryb_zdalny=request.param),
        _ustaw_zajety=lambda zajety: None,
        wyslane=wyslane,
    )
    return atrapa


def _zaznacz(okno, pozycje: list[PlatnoscDoZaplaty]) -> None:
    # Ta sama droga co w oknie: lista „Do zapłaty” wypełnia tabelę i `_pozycje_do_zaplaty` przez `_ustaw_do_zaplaty`.
    EkranKontrahenci._ustaw_do_zaplaty(okno, pozycje)
    model = okno._tabela_do_zaplaty.selectionModel()
    for wiersz in range(len(pozycje)):
        indeks = okno._tabela_do_zaplaty.model().index(wiersz, 0)
        model.select(indeks, QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)


def test_dwoch_dostawcow_pokazuje_odmowe_i_nie_zleca(okno, monkeypatch):
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a[2]))
    _zaznacz(okno, [_platnosc(1, "FV/A", "1111111111"), _platnosc(2, "FV/B", "2222222222")])

    EkranKontrahenci._generuj_identyfikator(okno)

    assert ostrzezenia and "jeden sprzedawca" in ostrzezenia[0]
    assert okno.wyslane == []


def test_zgodne_zaznaczenie_po_potwierdzeniu_zleca_identyfikatory_faktur(okno, monkeypatch):
    monkeypatch.setattr(ekran_kontrahentow, "potwierdz_nieodwracalne", lambda *a, **k: True)
    _zaznacz(okno, [_platnosc(1, "FV/A", "1111111111"), _platnosc(2, "FV/B", "1111111111")])

    EkranKontrahenci._generuj_identyfikator(okno)

    assert len(okno.wyslane) == 1
    (_watek, _id, funkcja), parametry = okno.wyslane[0]
    oczekiwane = ekran_kontrahentow.polecenia.wykonaj_ksef_identyfikator_zbiorczy
    if okno._watek.tryb_zdalny:
        # Zdalnie polecenie idzie w potwierdzeniu z dialogu; bez niego wątek odmawia (okno.brak_potwierdzenia).
        assert isinstance(funkcja, Potwierdzone)
        assert funkcja.polecenie is oczekiwane
    else:
        assert funkcja is oczekiwane
    assert parametry["faktury_zakupu_ids"] == (1, 2)
    assert parametry["srodowisko"] == "prod"


def test_odpowiedz_nie_nie_zleca_nic(okno, monkeypatch):
    """Pytanie idzie przez `potwierdz_nieodwracalne` (przycisk domyślny „Anuluj”), a odmowa nie zleca nic.
    Pytanie pada dokładnie raz i niesie środowisko, dostawcę, liczbę faktur oraz napis „Wygeneruj w KSeF”.
    Na starym kodzie pytał `QMessageBox.question`, więc ta atrapa nie była wołana i asercja na licznik pada.
    """
    pytania: list[tuple[str, str, str, str]] = []

    def atrapa(rodzic, tytul, podtytul="", skutki="", napis_potwierdzenia=""):
        pytania.append((tytul, podtytul, skutki, napis_potwierdzenia))
        return False

    monkeypatch.setattr(ekran_kontrahentow, "potwierdz_nieodwracalne", atrapa)
    _zaznacz(okno, [_platnosc(1, "FV/A", "1111111111"), _platnosc(2, "FV/B", "1111111111")])

    EkranKontrahenci._generuj_identyfikator(okno)

    assert len(pytania) == 1
    _tytul, podtytul, skutki, napis = pytania[0]
    assert "prod" in podtytul
    assert "2 faktur" in skutki and "Dostawca testowy" in skutki
    assert napis == "Wygeneruj w KSeF"
    assert okno.wyslane == []
