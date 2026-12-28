"""Okna dialogowe ekranu Środki trwałe: przyjęcie środka trwałego do
ewidencji, plan odpisów i informacja, które odpisy trafiły już do księgi.

- `PrzyjmijSrodekDialog` — zbiera dane nowego środka trwałego PRZED
  wywołaniem `polecenia.przyjmij_srodek_trwaly`. Wartość początkowa i
  stawka amortyzacji roczna wpisywane jako napisy i zamieniane na
  `Decimal` WYŁĄCZNIE przez `core.kwoty.parsuj_kwote`/`parsuj_procent`
  (domena) — ten dialog sam nie liczy.

- `PlanOdpisowDialog` — pokazuje harmonogram odpisów gotowy z
  `kpir.srodki_trwale.plan_odpisow` (wątek roboczy), z wyraźnym
  oznaczeniem, które raty mają już wpis w księdze.

- `ZaksiegujOdpisDialog` — zbiera miesiąc PRZED wywołaniem
  `polecenia.zaksieguj_odpis` (`uslugi.kpir.zaksieguj_odpis_i_eksportuj`
  pod spodem — inwariant eksportu audytowego i blokada zamkniętego
  miesiąca, patrz `uslugi/kpir.py`)."""

from __future__ import annotations

from datetime import date
from typing import Any

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (

    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QPlainTextEdit,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote, parsuj_procent
from eliczydlo.gui import powloka
from eliczydlo.gui.dialogi import OknoPotwierdzenia, PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.formularz_zapisu import FormularzZapisu, Pole
from eliczydlo.gui.uklady import PoleWyboruZawijane, napis_zawijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.klienci import polecenia
from eliczydlo.kpir.srodki_trwale import (

    POWODY_INNEGO_ZBYCIA,
    PRZYCZYNY_ZBYCIA,
    podstawa_limitu_samochodu,
    OPISY_RODZAJOW_WNIP,
    RODZAJE_SKLADNIKA,
    SPOSOBY_NABYCIA,
    PozycjaPlanuOdpisow,
    WierszSrodkaTrwalego,
    WpisFakturyDoZbycia,
)
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi.ksiegi import PlanNaprawyLimitu


#: Odpowiedź o KŚT 745 bez kategorii: samochód elektryczny, który nie jest osobowy. Ten sam tekst w przyjęciu i w uzupełnieniu.
_OPIS_NIE_OSOBOWY = "KŚT 745: samochód elektryczny inny niż osobowy"


def _dodaj_kategorie_samochodu(kategoria: QComboBox, *, z_nie_osobowym: bool) -> None:
    """Pozycje lit. a–c z limitami z rejestru na dziś. `z_nie_osobowym` dokłada odpowiedź `nie_osobowy`, którą przy
    przyjęciu zapisuje się od razu. Uzupełnienie dokłada ją zawsze, a na torze spółki jest tylko ona."""
    dzis = date.today()
    limit_a = rejestr_regul.liczba_tekst(rejestr_regul.SAMOCHOD_LIMIT_KAT_A, dzis)
    limit_b = rejestr_regul.liczba_tekst(rejestr_regul.SAMOCHOD_LIMIT_KAT_B, dzis)
    limit_c = rejestr_regul.liczba_tekst(rejestr_regul.SAMOCHOD_LIMIT_KAT_C, dzis)
    limit_c_przed_2026 = rejestr_regul.liczba_tekst(rejestr_regul.SAMOCHOD_LIMIT_KAT_C_PRZED_2026, dzis)
    kategoria.addItem(f"lit. a: elektryczny lub wodorowy, {limit_a} zł", "a")
    kategoria.addItem(f"lit. b: CO2 poniżej 50 g/km, {limit_b} zł", "b")
    kategoria.addItem(
        f"lit. c: CO2 od 50 g/km, {limit_c} zł (wprowadzony przed 1.01.2026: {limit_c_przed_2026} zł)",
        "c",
    )
    if z_nie_osobowym:
        kategoria.addItem(_OPIS_NIE_OSOBOWY, "nie_osobowy")


def _ukryj_wiersz_formularza(formularz: QFormLayout, *pola: QWidget) -> None:
    """Chowa etykiety i pola wiersza formularza, którego tor nie przyjmuje: zostają w kodzie, nie w ekranie."""
    for pole in pola:
        etykieta = formularz.labelForField(pole)
        if etykieta is not None:
            etykieta.hide()
        pole.hide()


class PrzyjmijSrodekDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        faktury_zakupu: list[tuple[int, str]] | None = None,
        tor_jdg: bool = True,
    ) -> None:
        """`faktury_zakupu`: (id, opis) faktur zakupu, których kosztem może być
        ten środek. Listy nie czyta dialog: podaje ją ekran z usługi. `tor_jdg=False` (spółka na księgach
        handlowych) ukrywa pola odpisów sprzed programu: usługa ich nie przyjmuje."""
        super().__init__(parent)
        self.setWindowTitle("Przyjęcie środka trwałego do ewidencji")

        self._pole_nazwa = QLineEdit()
        self._pole_kst = QLineEdit()
        self._pole_kst.setToolTip("Symbol Klasyfikacji Środków Trwałych, np. „491”.")
        self._data_przyjecia = QDateEdit(QDate.currentDate())
        self._data_przyjecia.setCalendarPopup(True)
        self._pole_wartosc = QLineEdit()
        self._pole_wartosc.setPlaceholderText("np. 12 000,00")
        self._pole_stawka = QLineEdit()
        self._pole_stawka.setPlaceholderText("puste = z Wykazu stawek, np. 20 (% rocznie)")
        self._rodzaj_stawki = QComboBox()
        self._rodzaj_stawki.addItem("bez podanego rodzaju (stawka z Wykazu)", None)
        self._rodzaj_stawki.addItem("obniżona (art. 22i ust. 5)", "obnizona")
        self._rodzaj_stawki.addItem("indywidualna (art. 22j)", "indywidualna")
        self._rodzaj_skladnika = QComboBox()
        self._rodzaj_skladnika.addItem("bez podanego rodzaju (środek trwały)", None)
        for kod, opis in RODZAJE_SKLADNIKA.items():
            self._rodzaj_skladnika.addItem(opis, kod)
        self._rodzaj_wnip = QComboBox()
        self._rodzaj_wnip.addItem("nie dotyczy", None)
        for kod, opis in OPISY_RODZAJOW_WNIP.items():
            self._rodzaj_wnip.addItem(opis, kod)
        self._metoda = QComboBox()
        self._metoda.addItem("liniowa (art. 22i)", "liniowa")
        self._metoda.addItem("degresywna (art. 22k ust. 1)", "degresywna")
        self._metoda.addItem("jednorazowa (art. 22k ust. 7)", "jednorazowa")
        self._kategoria = QComboBox()
        # Pozycje z limitami mają ~90 znaków: szerokość listy idzie za stałą długością, nie za najdłuższym zdaniem.
        self._kategoria.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._kategoria.setMinimumContentsLength(40)
        self._kategoria.addItem("nie dotyczy (nie samochód osobowy)", None)
        _dodaj_kategorie_samochodu(self._kategoria, z_nie_osobowym=True)
        # Pola wyboru z długim napisem zawijają się w szerokości formularza (bez tego KŚT 110 rozpychał dialog do 1414 px).
        self._uzywany = PoleWyboruZawijane("Środek używany albo ulepszony przed wprowadzeniem do ewidencji (art. 22j)")
        self._uprawnienie = PoleWyboruZawijane(
            "Potwierdzam uprawnienie do jednorazowego odpisu (art. 22k ust. 7)"
        )
        self._niemieszkalny = PoleWyboruZawijane(
            "Budynek albo lokal (grupa 1 KŚT): potwierdzam, że nie jest mieszkalny (art. 22c pkt 2)"
        )
        self._placowka = PoleWyboruZawijane(
            "KŚT 110: potwierdzam, że budynek należy do placówki opiekuńczo-wychowawczej albo domu opieki społecznej "
            "bez opieki medycznej (stawka 2,5 % podana wprost)"
        )
        self._odpisy_przed = QLineEdit()
        self._odpisy_przed.setPlaceholderText("suma z lat sprzed KPiR w programie, np. 1 800,00 (puste = brak)")
        self._odpisy_przed_do = QLineEdit()
        self._odpisy_przed_do.setPlaceholderText("RRRR-MM, ostatni objęty miesiąc (puste = brak)")
        self._odpisy_przed_zaliczone = QLineEdit()
        self._odpisy_przed_zaliczone.setPlaceholderText("zaliczone do kosztów, tylko samochód powyżej limitu (puste = brak)")
        self._faktura = QComboBox()
        self._faktura.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._faktura.setMinimumContentsLength(40)
        self._faktura.addItem("— brak (środek bez faktury w programie) —", None)
        for id_faktury, opis in faktury_zakupu or []:
            self._faktura.addItem(opis, id_faktury)

        formularz = QFormLayout()
        formularz.addRow("Nazwa:", self._pole_nazwa)
        formularz.addRow("KŚT:", self._pole_kst)
        formularz.addRow("Data przyjęcia:", self._data_przyjecia)
        formularz.addRow("Wartość początkowa:", self._pole_wartosc)
        formularz.addRow("Stawka amortyzacji roczna (%):", self._pole_stawka)
        formularz.addRow("Rodzaj stawki (przy stawce podanej wprost):", self._rodzaj_stawki)
        formularz.addRow("Rodzaj składnika:", self._rodzaj_skladnika)
        formularz.addRow("Rodzaj WNiP (wymagany przy WNiP):", self._rodzaj_wnip)
        formularz.addRow("Metoda amortyzacji:", self._metoda)
        formularz.addRow("Kategoria samochodu osobowego:", self._kategoria)
        formularz.addRow("", self._uzywany)
        formularz.addRow("", self._uprawnienie)
        formularz.addRow("", self._niemieszkalny)
        formularz.addRow("", self._placowka)
        formularz.addRow("Odpisy sprzed programu (zł):", self._odpisy_przed)
        formularz.addRow("Ostatni miesiąc objęty tymi odpisami:", self._odpisy_przed_do)
        formularz.addRow("Zaliczone do kosztów (zł):", self._odpisy_przed_zaliczone)
        if not tor_jdg:
            _ukryj_wiersz_formularza(formularz, self._odpisy_przed, self._odpisy_przed_do, self._odpisy_przed_zaliczone)
        formularz.addRow("Faktura zakupu, z której wynika:", self._faktura)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        przycisk_przyjmij = przyciski.button(QDialogButtonBox.StandardButton.Ok)
        przycisk_przyjmij.setText("Przyjmij do ewidencji")
        przycisk_przyjmij.setProperty("rola", "glowny")
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        # Pola w przewijaniu, przyciski zawsze na dole (wzór kreatora faktury): 900 x 700 px mieści się na ekranie
        # 1180 x 820 px, a dłuższa treść przewija się w pionie.
        wnetrze = QWidget()
        wnetrze.setLayout(formularz)
        przewijanie = QScrollArea()
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)
        # `Ignored` w pionie: wysokość treści nie ma ciągnąć za sobą wysokości dialogu.
        przewijanie.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored)
        przewijanie.setWidget(wnetrze)

        uklad = QVBoxLayout(self)
        uklad.addWidget(przewijanie)
        uklad.addWidget(przyciski)
        self.resize(900, 700)

    def nazwa(self) -> str:
        return self._pole_nazwa.text().strip()

    def kst(self) -> str:
        return self._pole_kst.text().strip()

    def data_przyjecia(self):
        return self._data_przyjecia.date().toPython()

    def wartosc_poczatkowa(self):
        """`Decimal` gotowy z `core.kwoty.parsuj_kwote` — rzuca
        `NieprawidloweDaneError` na tekst nieparsowalny, łapane przez
        wołający ekran."""
        return parsuj_kwote(self._pole_wartosc.text())

    def stawka_amortyzacji_roczna(self):
        """`Decimal` (ułamek 0-1) gotowy z `core.kwoty.parsuj_procent`; `None`, gdy pole
        puste: wtedy stawka idzie z Wykazu stawek dla KŚT."""
        if not self._pole_stawka.text().strip():
            return None
        return parsuj_procent(self._pole_stawka.text())

    def rodzaj_stawki(self) -> str | None:
        """`obnizona` albo `indywidualna`, gdy użytkownik wybrał; `None` = bez podanego rodzaju."""
        return self._rodzaj_stawki.currentData()

    def rodzaj_skladnika(self) -> str | None:
        """`wnip` albo `srodek_trwaly`; `None` = bez podanego rodzaju (zwykły środek)."""
        return self._rodzaj_skladnika.currentData()

    def rodzaj_wnip(self) -> str | None:
        """Rodzaj WNiP z `OPISY_RODZAJOW_WNIP`; wymagany, gdy składnik jest WNiP."""
        return self._rodzaj_wnip.currentData()

    def metoda(self) -> str:
        return self._metoda.currentData()

    def kategoria_samochodu(self) -> str | None:
        return self._kategoria.currentData()

    def uzywany(self) -> bool:
        return self._uzywany.isChecked()

    def uprawnienie_jednorazowe(self) -> bool:
        return self._uprawnienie.isChecked()

    def potwierdzam_niemieszkalny(self) -> bool:
        return self._niemieszkalny.isChecked()

    def potwierdzam_placowke(self) -> bool:
        return self._placowka.isChecked()

    def faktura_zakupu_id(self) -> int | None:
        return self._faktura.currentData()

    def odpisy_przed_programem(self):
        """`Decimal` z pola albo `None`, gdy puste; zamianę robi `core.kwoty.parsuj_kwote`, a błąd odmawia."""
        tekst = self._odpisy_przed.text().strip()
        return parsuj_kwote(tekst) if tekst else None

    def odpisy_przed_programem_do(self) -> str | None:
        return self._odpisy_przed_do.text().strip() or None

    def odpisy_przed_programem_zaliczone(self):
        """`Decimal` z pola albo `None`, gdy puste; zamianę robi `core.kwoty.parsuj_kwote`."""
        tekst = self._odpisy_przed_zaliczone.text().strip()
        return parsuj_kwote(tekst) if tekst else None


class ZakupNieSrodekDialog(QDialog):
    """Wybór zakupu oznaczonego jako środek, który był towarem, i uzasadnienie.
    Lista (id, opis) idzie z ekranu z usługi; dialog nie czyta bazy."""

    def __init__(self, faktury: list[tuple[int, str]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Zakup oznaczony jako środek, a to towar")
        self._faktura = QComboBox()
        for id_faktury, opis in faktury:
            self._faktura.addItem(opis, id_faktury)
        self._uzasadnienie = QLineEdit()
        self._uzasadnienie.setPlaceholderText("np. materiał zużyty w produkcji, nie wyposażenie")

        formularz = QFormLayout()
        formularz.addRow("Zakup:", self._faktura)
        formularz.addRow("Dlaczego to nie środek trwały:", self._uzasadnienie)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Zapisz decyzję")
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def faktura_zakupu_id(self) -> int | None:
        return self._faktura.currentData()

    def uzasadnienie(self) -> str:
        return self._uzasadnienie.text().strip()


class PlanOdpisowDialog(QDialog):
    _KOLUMNY = ("Miesiąc", "Kwota", "Status")

    def __init__(
        self,
        srodek: WierszSrodkaTrwalego,
        plan: tuple[PozycjaPlanuOdpisow, ...],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Plan odpisów — {srodek.nazwa}")
        self.resize(560, 520)

        tabela = QTableWidget(len(plan), len(self._KOLUMNY))
        tabela.setHorizontalHeaderLabels(self._KOLUMNY)
        # PRZED trybami per kolumna niżej — `zastosuj_wyglad_tabeli`
        # ustawia tryb WSZYSTKICH sekcji nagłówka na `Interactive`
        # (`powloka.py`), więc wołane po nadpisałoby tryby kolumn.
        powloka.zastosuj_wyglad_tabeli(tabela)
        tabela.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        naglowek_tabeli = tabela.horizontalHeader()
        # "Status" (kolumna 2) ma treść zmiennej i czasem długiej
        # szerokości ("zaksięgowany (kpir_wpis id=N)"). Każda kolumna
        # dopasowuje szerokość do zawartości, a nadmiar przewija się w bok;
        # rozciągnięta kolumna zwijałaby się do zera w wąskim oknie.
        naglowek_tabeli.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_tabeli.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_tabeli.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)

        for wiersz_nr, pozycja in enumerate(plan):
            tabela.setItem(wiersz_nr, 0, QTableWidgetItem(pozycja.miesiac))
            item_kwota = QTableWidgetItem(f"{formatuj_kwote(pozycja.kwota)} zł")
            item_kwota.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            tabela.setItem(wiersz_nr, 1, item_kwota)
            if not pozycja.zaksiegowany:
                opis_status = "planowany"
            elif pozycja.kpir_wpis_id is not None:
                opis_status = f"zaksięgowany (kpir_wpis id={pozycja.kpir_wpis_id})"
            else:
                opis_status = "zaksięgowany"
            tabela.setItem(wiersz_nr, 2, QTableWidgetItem(opis_status))

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            QLabel(
                f"Wartość początkowa: {formatuj_kwote(srodek.wartosc_poczatkowa)} zł — "
                f"{len(plan)} rat"
            )
        )
        uklad.addWidget(tabela)

        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setProperty("rola", "glowny")
        przyciski.accepted.connect(self.accept)
        uklad.addWidget(przyciski)


class NaprawaLimituDialog(QDialog):
    """Podgląd naprawy nkup z limitu samochodu: tekst planu z usługi, przewijany. Okno nic nie liczy. Zatwierdzenie
    wysyła kod z tego podglądu; gdy naprawy nie ma, jest nieaktywne, a tekst podaje powód."""

    def __init__(self, plan: PlanNaprawyLimitu, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.plan = plan
        self.setWindowTitle(f"Napraw limit samochodu — składnik {plan.srodek_trwaly_id}")
        self.setMinimumSize(640, 420)

        self.tekst_planu = QPlainTextEdit()
        self.tekst_planu.setReadOnly(True)
        self.tekst_planu.setPlainText(plan.tekst)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        self.przycisk_zatwierdz = przyciski.button(QDialogButtonBox.StandardButton.Ok)
        self.przycisk_zatwierdz.setText("Zatwierdź naprawę")
        self.przycisk_zatwierdz.setProperty("rola", "glowny")
        self.przycisk_zatwierdz.setEnabled(bool(plan.naprawy))
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self.tekst_planu)
        uklad.addWidget(przyciski)


class TekstDoOdczytuDialog(QDialog):
    """Komunikat z tekstem do przeczytania i zaznaczenia. Pole tylko do odczytu przewija się, więc dłuższe zdanie
    usługi mieści się w oknie 820 px."""

    def __init__(self, tytul: str, tekst: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tytul)
        self.setMinimumSize(640, 240)

        pole = QPlainTextEdit()
        pole.setReadOnly(True)
        pole.setPlainText(tekst)

        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        przyciski.accepted.connect(self.accept)

        uklad = QVBoxLayout(self)
        uklad.addWidget(pole)
        uklad.addWidget(przyciski)


class ZaksiegujOdpisDialog(QDialog):
    def __init__(self, srodek: WierszSrodkaTrwalego, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Zaksięguj odpis — {srodek.nazwa}")

        self._pole_miesiac = QLineEdit()
        self._pole_miesiac.setPlaceholderText("RRRR-MM")
        self._pole_miesiac.setToolTip(
            "Miesiąc księgi, do którego trafi odpis amortyzacyjny — musi być "
            "otwarty (nie zamknięty)."
        )

        formularz = QFormLayout()
        formularz.addRow("Miesiąc (RRRR-MM):", self._pole_miesiac)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        przycisk_zaksieguj = przyciski.button(QDialogButtonBox.StandardButton.Ok)
        przycisk_zaksieguj.setText("Zaksięguj odpis")
        przycisk_zaksieguj.setProperty("rola", "glowny")
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            napis_zawijany(
                "Kwotę odpisu za wskazany miesiąc pokaże wynik po zaksięgowaniu: plan, a przy samochodzie "
                "także limit kosztu, ustala program dla tego miesiąca."
            )
        )
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def miesiac(self) -> str:
        return self._pole_miesiac.text().strip()


class ZmienStawkeDialog(QDialog):
    """Stawka amortyzacyjna składnika na jeden rok podatkowy (art. 22i ust. 9 PIT,
    art. 16i ust. 9 CIT). Zbiera rok, stawkę w procentach i przypadek podwyższenia PRZED
    wywołaniem `polecenia.zmien_stawke_roku`. Termin, granice i tor sprawdza usługa;
    dialog nie liczy i nie zna terminu."""

    def __init__(self, srodek: WierszSrodkaTrwalego, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Stawka na rok — {srodek.nazwa}")

        self._pole_rok = QLineEdit()
        self._pole_rok.setPlaceholderText("RRRR, np. 2027")
        self._pole_stawka = QLineEdit()
        self._pole_stawka.setPlaceholderText("np. 20 %")
        self._przypadek = QComboBox()
        self._przypadek.addItem("obniżenie (bez przypadku)", None)
        for przypadek in polecenia.przypadki_podwyzszenia_stawki():
            self._przypadek.addItem(przypadek.opis, przypadek.kod)

        formularz = QFormLayout()
        formularz.addRow("Rok podatkowy:", self._pole_rok)
        formularz.addRow("Stawka:", self._pole_stawka)
        formularz.addRow("Przypadek podwyższenia:", self._przypadek)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            napis_zawijany(
                "Nowa stawka obowiązuje odpisy całego wskazanego roku. Od 2027 roku "
                "termin to zeznanie za ten rok; po nim zmiany nie ma."
            )
        )
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def rok(self) -> int:
        tekst = self._pole_rok.text().strip()
        if len(tekst) != 4 or not tekst.isdigit():
            raise NieprawidloweDaneError("Rok podaj czterema cyframami, np. 2027.")
        return int(tekst)

    def stawka(self) -> str:
        """Napis wpisany przez użytkownika; zamianę na ułamek robi ekran przez `core.kwoty.parsuj_procent`."""
        return self._pole_stawka.text()

    def podstawa(self) -> str | None:
        return self._przypadek.currentData()


class ZbadzSkladnikDialog(OknoPotwierdzenia):
    """Formularz zbycia składnika majątku — NIEODWRACALNE:
    `kpir.srodki_trwale.zbadz_skladnik` nie zna cofania
    (`KpirError` z kodem `kpir.zbycie_niemozliwe`, gdy `srodek['data_zbycia']` już jest
    ustawione). Sprzedaż udokumentowaną fakturą z programu wskazuje się wpisem KPiR
    z listy (`przychod_z_kpir_wpisu_id`): przychód bierze się z tego wpisu. Przy wpisie z listy
    pole `Przychód` to część wpisu przypadająca na ten składnik, a 0,00 to cały wpis. Bez wpisu
    to przychód ze zbycia; odpłatne zbycie bez wpisu i bez kwoty `kpir.zbycie_bez_przychodu` odmawia.

    Podklasa `dialogi.OknoPotwierdzenia` — to JEDYNE miejsce czerwonego
    przycisku w programie (`test_gui_komponenty
    .test_czerwony_przycisk_istnieje_tylko_w_oknie_potwierdzenia` pilnuje
    tego statycznie). Formularz (data, przyczyna, dokument, przychód) jest
    wstawiany do JUŻ zbudowanego układu rodzica, między bannerem a rzędem
    przycisków."""

    def __init__(
        self,
        srodek: WierszSrodkaTrwalego,
        wpisy_faktur: tuple[WpisFakturyDoZbycia, ...],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(
            parent,
            f"Zbycie składnika — {srodek.nazwa}",
            skutki=(
                f"Zbycie składnika „{srodek.nazwa}” jest NIEODWRACALNE. Amortyzacja "
                "kończy się z miesiącem zbycia, a ewidencja nie zna cofania. "
                "Jeśli sprzedaż jest już zaksięgowana fakturą z tego programu, wybierz tę fakturę "
                "z listy, żeby przychód nie został policzony podwójnie."
            ),
            napis_potwierdzenia="Zbądź składnik",
        )

        self._data_zbycia = QDateEdit(QDate.currentDate())
        self._data_zbycia.setCalendarPopup(True)

        self._przyczyna = QComboBox()
        # Bez domyślnej przyczyny: sprzedaż trzeba wybrać, a nie dostać jako pierwszą pozycję listy.
        self._przyczyna.addItem("wybierz przyczynę", None)
        for kod, opis in PRZYCZYNY_ZBYCIA.items():
            self._przyczyna.addItem(opis, kod)

        self._powod_innego = QComboBox()
        self._powod_innego.addItem("nie dotyczy", None)
        for kod, opis in POWODY_INNEGO_ZBYCIA.items():
            self._powod_innego.addItem(opis, kod)

        # Przy likwidacji samochodu wymagana odpowiedź (art. 23 ust. 1 pkt 48 ustawy o PIT); reguły sprawdza usługa.
        self._ubezpieczony = QComboBox()
        self._ubezpieczony.addItem("nie dotyczy (nie likwidacja samochodu)", None)
        self._ubezpieczony.addItem("samochód był objęty ubezpieczeniem dobrowolnym", True)
        self._ubezpieczony.addItem("samochód nie był objęty ubezpieczeniem dobrowolnym", False)

        self._pole_dokument = QLineEdit()
        self._pole_dokument.setPlaceholderText("np. Faktura sprzedaży nr 12/2026")

        self._wpis_faktury = QComboBox()
        # Pozycje idą z bazy (opis faktury z dowodem i kwotą): szerokość listy nie rośnie za najdłuższym wpisem.
        self._wpis_faktury.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._wpis_faktury.setMinimumContentsLength(40)
        self._wpis_faktury.addItem("Sprzedaży nie ma jeszcze w KPiR (przychód wpisz niżej)", None)
        for wpis in wpisy_faktur:
            numer = wpis.dowod or "bez numeru"
            self._wpis_faktury.addItem(
                f"{wpis.miesiac} · {numer} · {wpis.zrodlo} · {wpis.opis} · dostępne {formatuj_kwote(wpis.dostepny)} zł",
                wpis.id,
            )

        self._pole_przychod = QLineEdit()
        self._pole_przychod.setPlaceholderText("0,00")

        formularz = QFormLayout()
        formularz.addRow("Data zbycia:", self._data_zbycia)
        formularz.addRow("Przyczyna:", self._przyczyna)
        formularz.addRow("Powód przy „inne”:", self._powod_innego)
        formularz.addRow("Ubezpieczenie (samochód przy likwidacji):", self._ubezpieczony)
        formularz.addRow("Dokument:", self._pole_dokument)
        formularz.addRow("Faktura z KPiR:", self._wpis_faktury)
        formularz.addRow("Przychód ze zbycia:", self._pole_przychod)
        podpowiedz = QLabel(
            "Przy fakturze z listy: 0,00 znaczy cały wpis, a wpisana kwota znaczy część "
            "przypadającą na ten składnik. Bez faktury z listy: przychód ze zbycia."
        )
        podpowiedz.setWordWrap(True)
        formularz.addRow(podpowiedz)
        # `OknoPotwierdzenia.__init__` układa: nagłówek(0), podtytuł(1),
        # banner(2), rozpychacz(3), przyciski(4) — formularz wchodzi
        # MIĘDZY banner a rozpychacz.
        self.uklad.insertLayout(3, formularz)

    def accept(self) -> None:
        """Zapisuje odpowiedzi przed zamknięciem okna. `exec` usuwa okno (`WA_DeleteOnClose`), więc po nim widżety
        nie istnieją i czytanie pól zawodzi. Odczyty idą z zapisanych wartości."""
        self._odpowiedzi = {
            "data_zbycia": self._data_zbycia.date().toPython(),
            "przyczyna": self._przyczyna.currentData(),
            "dokument": self._pole_dokument.text().strip(),
            "powod_innego": self._powod_innego.currentData(),
            "ubezpieczony": self._ubezpieczony.currentData(),
            "wpis_kpir_id": self._wpis_faktury.currentData(),
            # Surowy tekst: błąd kwoty ma wyjść z `przychod()` do wołającego, a nie z `accept`.
            "przychod": self._pole_przychod.text(),
        }
        super().accept()

    def _odpowiedz(self, klucz: str):
        return self._odpowiedzi[klucz]

    def data_zbycia(self):
        return self._odpowiedz("data_zbycia")

    def przyczyna(self) -> str | None:
        """Kod przyczyny; `None`, gdy użytkownik jej nie wybrał."""
        return self._odpowiedz("przyczyna")

    def dokument(self) -> str:
        return self._odpowiedz("dokument")

    def powod_innego(self) -> str | None:
        """Powód przy przyczynie „inne”; od niego zależy, czy niezamortyzowana wartość jest kosztem."""
        return self._odpowiedz("powod_innego")

    def ubezpieczony_dobrowolnie(self) -> bool | None:
        """Odpowiedź o ubezpieczeniu dobrowolnym; `None`, gdy pole nie dotyczy (wtedy usługa pyta, jeśli trzeba)."""
        return self._odpowiedz("ubezpieczony")

    def wpis_kpir_id(self) -> int | None:
        """Id wpisu KPiR faktury z listy; `None` przy sprzedaży bez faktury z programu."""
        return self._odpowiedz("wpis_kpir_id")

    def przychod(self):
        """`Decimal` gotowy z `core.kwoty.parsuj_kwote` — patrz
        `PrzyjmijSrodekDialog.wartosc_poczatkowa` wyżej."""
        return parsuj_kwote(self._odpowiedz("przychod"))


class UzupelnijDaneJpkStDialog(QDialog):
    """Formularz metadanych JPK_ST(1) brakujących u środków przyjętych
    przed migracją 0022. Puste pole = „nie zmieniaj" — dokładnie
    zachowanie `kpir.srodki_trwale.uzupelnij_dane_jpk_st` (`None` nie jest
    „wyczyść"), więc formularz nie musi znać obecnych wartości, żeby ich
    nie nadpisać pustką."""

    _BRAK = "— nie zmieniaj —"

    def __init__(
        self, srodek: WierszSrodkaTrwalego, parent: QWidget | None = None, *, tor_jdg: bool = True
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Uzupełnij kartotekę — {srodek.nazwa}")

        self._rodzaj = QComboBox()
        self._rodzaj.addItem(self._BRAK, None)
        for kod, opis in RODZAJE_SKLADNIKA.items():
            self._rodzaj.addItem(opis, kod)

        self._sposob = QComboBox()
        self._sposob.addItem(self._BRAK, None)
        for kod, opis in SPOSOBY_NABYCIA.items():
            self._sposob.addItem(opis, kod)

        # JDG podaje lit. a, b albo c albo odpowiedź „nie_osobowy”. Spółka nie podaje kategorii, więc widzi tylko
        # „nie_osobowy”: limit jej odpisu liczy się z napędu i emisji, a odpowiedź dla KŚT 745 jest jej potrzebna.
        self._kategoria = QComboBox()
        # Pozycje z limitami mają ~90 znaków: szerokość listy idzie za stałą długością, nie za najdłuższym zdaniem.
        self._kategoria.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._kategoria.setMinimumContentsLength(40)
        self._kategoria.addItem(self._BRAK, None)
        if tor_jdg:
            _dodaj_kategorie_samochodu(self._kategoria, z_nie_osobowym=True)
        else:
            self._kategoria.addItem(_OPIS_NIE_OSOBOWY, "nie_osobowy")

        self._pole_data_nabycia = QLineEdit()
        self._pole_data_nabycia.setPlaceholderText("RRRR-MM-DD (opcjonalnie)")

        self._pole_dokument = QLineEdit()
        self._pole_dokument.setPlaceholderText("np. Faktura VAT nr … (opcjonalnie)")

        self._pole_wydatki = QLineEdit()
        self._pole_wydatki.setPlaceholderText("np. 12 000,00; 0,00 dla darowizny")

        self._placowka = PoleWyboruZawijane(
            "KŚT 110: potwierdzam, że budynek należy do placówki opiekuńczo-wychowawczej albo domu opieki "
            "społecznej bez opieki medycznej (bez tego potwierdzenia odpis nie jest księgowany)"
        )

        self._odpisy_przed = QLineEdit()
        self._odpisy_przed.setPlaceholderText("suma z lat sprzed KPiR w programie (puste = nie zmieniaj)")
        self._odpisy_przed_do = QLineEdit()
        self._odpisy_przed_do.setPlaceholderText("RRRR-MM, ostatni objęty miesiąc (puste = nie zmieniaj)")
        self._odpisy_przed_zaliczone = QLineEdit()
        self._odpisy_przed_zaliczone.setPlaceholderText("zaliczone do kosztów, tylko samochód powyżej limitu (puste = nie zmieniaj)")

        formularz = QFormLayout()
        formularz.addRow("Rodzaj składnika:", self._rodzaj)
        formularz.addRow("Sposób nabycia:", self._sposob)
        formularz.addRow(
            f"Kategoria samochodu osobowego ({podstawa_limitu_samochodu(not tor_jdg)}):", self._kategoria
        )
        formularz.addRow("Data nabycia:", self._pole_data_nabycia)
        formularz.addRow("Dokument przyjęcia:", self._pole_dokument)
        formularz.addRow("Wydatki na nabycie (zł):", self._pole_wydatki)
        formularz.addRow("", self._placowka)
        formularz.addRow("Odpisy sprzed programu (zł):", self._odpisy_przed)
        formularz.addRow("Ostatni miesiąc objęty tymi odpisami:", self._odpisy_przed_do)
        formularz.addRow("Zaliczone do kosztów (zł):", self._odpisy_przed_zaliczone)
        if not tor_jdg:
            _ukryj_wiersz_formularza(formularz, self._odpisy_przed, self._odpisy_przed_do, self._odpisy_przed_zaliczone)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        przycisk_zapisz = przyciski.button(QDialogButtonBox.StandardButton.Ok)
        przycisk_zapisz.setText("Zapisz")
        przycisk_zapisz.setProperty("rola", "glowny")
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            QLabel(
                "Wypełnij WYŁĄCZNIE to, co chcesz uzupełnić — puste pola "
                "zostają nietknięte."
            )
        )
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def rodzaj_skladnika(self) -> str | None:
        return self._rodzaj.currentData()

    def sposob_nabycia(self) -> str | None:
        return self._sposob.currentData()

    def kategoria_samochodu(self) -> str | None:
        """Lit. a, b albo c (tylko JDG) albo `nie_osobowy` (oba tory); `None` = nie zmieniaj."""
        return self._kategoria.currentData()

    def data_nabycia_tekst(self) -> str:
        return self._pole_data_nabycia.text().strip()

    def dokument_przyjecia(self) -> str:
        return self._pole_dokument.text().strip()

    def wydatki_nabycia_tekst(self) -> str:
        """Kwota z pola; zamianę na `Decimal` robi ekran przez `core.kwoty.parsuj_kwote`. Pusta = nie zmieniaj."""
        return self._pole_wydatki.text().strip()

    def potwierdzam_placowke(self) -> bool:
        """Odznaczone = nie zmieniaj; zaznaczone zapisuje potwierdzenie placówki dla KŚT 110."""
        return self._placowka.isChecked()

    def odpisy_przed_programem(self):
        """`Decimal` z pola albo `None`, gdy puste (nie zmieniaj); zamianę robi `core.kwoty.parsuj_kwote`."""
        tekst = self._odpisy_przed.text().strip()
        return parsuj_kwote(tekst) if tekst else None

    def odpisy_przed_programem_do(self) -> str | None:
        return self._odpisy_przed_do.text().strip() or None

    def odpisy_przed_programem_zaliczone(self):
        """`Decimal` z pola albo `None`, gdy puste; zamianę robi `core.kwoty.parsuj_kwote`."""
        tekst = self._odpisy_przed_zaliczone.text().strip()
        return parsuj_kwote(tekst) if tekst else None


_POL_WYPOSAZENIE_LISTA = "wyposazenie_lista"
_POL_WYPOSAZENIE_DODAJ = "wyposazenie_dodaj"
_POLA_WYPOSAZENIA = (
    Pole("data_nabycia", "Data nabycia", "RRRR-MM-DD"),
    Pole("data_przyjecia", "Data przyjęcia", "RRRR-MM-DD"),
    Pole("numer_dowodu_zakupu", "Numer dowodu zakupu"),
    Pole("nazwa", "Nazwa"),
    Pole("cena_nabycia", "Cena nabycia", "np. 1 200,00"),
    Pole("uwagi", "Uwagi", opcjonalne=True),
)
_NAGLOWKI_WYPOSAZENIA = ("Lp", "Nazwa", "Data nabycia", "Data przyjęcia", "Nr dowodu zakupu", "Cena nabycia")


class WyposazenieDialog(QDialog):
    """Ewidencja wyposażenia: lista pozycji i dopisanie nowej. Każde pole wpisuje człowiek, program
    niczego nie podstawia; brak pola albo zła data to odmowa usługi z nazwą pola."""

    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip)
        self._pozycje: tuple = ()
        self._zajety = False

        self.setWindowTitle("Ewidencja wyposażenia")
        self.resize(860, 440)

        self._tabela = QTableWidget(0, len(_NAGLOWKI_WYPOSAZENIA))
        self._tabela.setHorizontalHeaderLabels(_NAGLOWKI_WYPOSAZENIA)
        powloka.zastosuj_wyglad_tabeli(self._tabela)
        self._przycisk_dodaj = QPushButton("Dodaj pozycję…")
        self._przycisk_dodaj.clicked.connect(self._dodaj)
        self._przycisk_odswiez = QPushButton("Odśwież")
        self._przycisk_odswiez.clicked.connect(self.odswiez)
        przycisk_zamknij = QPushButton("Zamknij")
        przycisk_zamknij.clicked.connect(self.reject)
        self._etykieta = QLabel()
        self._etykieta.setWordWrap(True)

        pasek = QHBoxLayout()
        pasek.addWidget(self._przycisk_dodaj)
        pasek.addStretch()
        pasek.addWidget(self._przycisk_odswiez)
        pasek.addWidget(przycisk_zamknij)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._tabela)
        uklad.addWidget(self._etykieta)
        uklad.addLayout(pasek)

        self._zaslona = powloka.NakladkaZajetosci(self)
        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        for id_polecenia in (_POL_WYPOSAZENIE_LISTA, _POL_WYPOSAZENIE_DODAJ):
            self._watek.router_bledow.zarejestruj(id_polecenia, self._blad)
        # Dialog otwiera się na każde kliknięcie nową instancją z tymi samymi id: bez wyrejestrowania
        # drugie otwarcie rzuciłoby ValueError w RouterBledow.zarejestruj.
        self.finished.connect(self._wyrejestruj_bledy)
        self.odswiez()

    def _wyrejestruj_bledy(self) -> None:
        router = self._watek.router_bledow
        router.wyrejestruj(_POL_WYPOSAZENIE_LISTA)
        router.wyrejestruj(_POL_WYPOSAZENIE_DODAJ)

    def odswiez(self) -> None:
        self._kontekst.wyslij(self._watek, _POL_WYPOSAZENIE_LISTA, polecenia.lista_wyposazenia)

    def _pokaz(self, pozycje) -> None:
        self._pozycje = tuple(pozycje)
        self._tabela.setRowCount(len(self._pozycje))
        for wiersz, pozycja in enumerate(self._pozycje):
            wartosci = (
                str(pozycja.lp),
                pozycja.nazwa,
                pozycja.data_nabycia,
                pozycja.data_przyjecia,
                pozycja.numer_dowodu_zakupu,
                pozycja.cena_nabycia,
            )
            for kolumna, tekst in enumerate(wartosci):
                self._tabela.setItem(wiersz, kolumna, QTableWidgetItem(tekst))
        if self._pozycje:
            self._etykieta.setText(f"Pozycji w ewidencji: {len(self._pozycje)}.")
        else:
            self._etykieta.setText("Ewidencja wyposażenia jest pusta. Dodaj pozycję przyciskiem na dole okna.")

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._zajety = zajety
        self._przycisk_dodaj.setEnabled(not zajety)
        self._przycisk_odswiez.setEnabled(not zajety)
        if zajety:
            self._zaslona.pokaz("Zapisywanie…")
        else:
            self._zaslona.ukryj()

    def _dodaj(self) -> None:
        dialog = FormularzZapisu("Dodaj pozycję ewidencji wyposażenia", _POLA_WYPOSAZENIA, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        w = dialog.wartosci()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WYPOSAZENIE_DODAJ,
            polecenia.dodaj_wyposazenie,
            opis=f"Dodanie pozycji wyposażenia: {w['nazwa']}.",
            data_nabycia=w["data_nabycia"],
            data_przyjecia=w["data_przyjecia"],
            numer_dowodu_zakupu=w["numer_dowodu_zakupu"],
            nazwa=w["nazwa"],
            cena_nabycia=w["cena_nabycia"],
            uwagi=w["uwagi"] or None,
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: Any) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_WYPOSAZENIE_LISTA:
            self._pokaz(wynik)
            return
        self._ustaw_zajety(False)
        QMessageBox.information(
            self, "Ewidencja wyposażenia", f"Dodano pozycję nr {wynik.lp}: {wynik.nazwa}."
        )
        self.odswiez()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)
