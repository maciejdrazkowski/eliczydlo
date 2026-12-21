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

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (

    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote, parsuj_procent
from eliczydlo.gui import powloka
from eliczydlo.gui.dialogi import OknoPotwierdzenia
from eliczydlo.klienci import polecenia
from eliczydlo.kpir.srodki_trwale import (

    PRZYCZYNY_ZBYCIA,
    RODZAJE_SKLADNIKA,
    SPOSOBY_NABYCIA,
    PozycjaPlanuOdpisow,
    WierszSrodkaTrwalego,
    WpisFakturyDoZbycia,
)
from eliczydlo.podatki import rejestr_regul


class PrzyjmijSrodekDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        faktury_zakupu: list[tuple[int, str]] | None = None,
    ) -> None:
        """`faktury_zakupu`: (id, opis) faktur zakupu, których kosztem może być
        ten środek. Listy nie czyta dialog: podaje ją ekran z usługi."""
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
        self._metoda = QComboBox()
        self._metoda.addItem("liniowa (art. 22i)", "liniowa")
        self._metoda.addItem("degresywna (art. 22k ust. 1)", "degresywna")
        self._metoda.addItem("jednorazowa (art. 22k ust. 7)", "jednorazowa")
        self._kategoria = QComboBox()
        self._kategoria.addItem("nie dotyczy (nie samochód osobowy)", None)
        dzis = date.today()
        limit_a = rejestr_regul.liczba_tekst(rejestr_regul.SAMOCHOD_LIMIT_KAT_A, dzis)
        limit_b = rejestr_regul.liczba_tekst(rejestr_regul.SAMOCHOD_LIMIT_KAT_B, dzis)
        limit_c = rejestr_regul.liczba_tekst(rejestr_regul.SAMOCHOD_LIMIT_KAT_C, dzis)
        self._kategoria.addItem(f"lit. a: elektryczny lub wodorowy, {limit_a} zł", "a")
        self._kategoria.addItem(f"lit. b: CO2 poniżej 50 g/km, {limit_b} zł", "b")
        self._kategoria.addItem(f"lit. c: CO2 od 50 g/km, {limit_c} zł", "c")
        self._uzywany = QCheckBox("Środek używany albo ulepszony przed wprowadzeniem do ewidencji (art. 22j)")
        self._uprawnienie = QCheckBox(
            "Potwierdzam uprawnienie do jednorazowego odpisu (art. 22k ust. 7)"
        )
        self._faktura = QComboBox()
        self._faktura.addItem("— brak (środek bez faktury w programie) —", None)
        for id_faktury, opis in faktury_zakupu or []:
            self._faktura.addItem(opis, id_faktury)

        formularz = QFormLayout()
        formularz.addRow("Nazwa:", self._pole_nazwa)
        formularz.addRow("KŚ T:", self._pole_kst)
        formularz.addRow("Data przyjęcia:", self._data_przyjecia)
        formularz.addRow("Wartość początkowa:", self._pole_wartosc)
        formularz.addRow("Stawka amortyzacji roczna (%):", self._pole_stawka)
        formularz.addRow("Metoda amortyzacji:", self._metoda)
        formularz.addRow("Kategoria samochodu osobowego:", self._kategoria)
        formularz.addRow("", self._uzywany)
        formularz.addRow("", self._uprawnienie)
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

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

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

    def metoda(self) -> str:
        return self._metoda.currentData()

    def kategoria_samochodu(self) -> str | None:
        return self._kategoria.currentData()

    def uzywany(self) -> bool:
        return self._uzywany.isChecked()

    def uprawnienie_jednorazowe(self) -> bool:
        return self._uprawnienie.isChecked()

    def faktura_zakupu_id(self) -> int | None:
        return self._faktura.currentData()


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
        # (`powloka.py`), więc wołane po nadpisałoby "Status" z powrotem
        # z `Stretch` na `Interactive`.
        powloka.zastosuj_wyglad_tabeli(tabela)
        tabela.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        naglowek_tabeli = tabela.horizontalHeader()
        # "Status" (kolumna 2) ma treść zmiennej i czasem długiej
        # szerokości ("zaksięgowany (kpir_wpis id=N)") — to ona się
        # rozciąga, "Miesiąc" i "Kwota" dopasowują szerokość do
        # zawartości. Bez tego "Status" obcinał się w połowie słowa
        #
        naglowek_tabeli.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_tabeli.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_tabeli.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)

        for wiersz_nr, pozycja in enumerate(plan):
            tabela.setItem(wiersz_nr, 0, QTableWidgetItem(pozycja.miesiac))
            item_kwota = QTableWidgetItem(f"{formatuj_kwote(pozycja.kwota)} zł")
            item_kwota.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            tabela.setItem(wiersz_nr, 1, item_kwota)
            opis_status = (
                f"zaksięgowany (kpir_wpis id={pozycja.kpir_wpis_id})"
                if pozycja.zaksiegowany
                else "planowany"
            )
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
            QLabel(f"Odpis miesięczny: {formatuj_kwote(srodek.odpis_miesieczny)} zł")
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
            QLabel(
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
        for kod, opis in PRZYCZYNY_ZBYCIA.items():
            self._przyczyna.addItem(opis, kod)

        self._pole_dokument = QLineEdit()
        self._pole_dokument.setPlaceholderText("np. Faktura sprzedaży nr 12/2026")

        self._wpis_faktury = QComboBox()
        self._wpis_faktury.addItem("Sprzedaży nie ma jeszcze w KPiR (przychód wpisz niżej)", None)
        for wpis in wpisy_faktur:
            numer = wpis.dowod or "bez numeru"
            self._wpis_faktury.addItem(
                f"{wpis.miesiac} · {numer} · {wpis.zrodlo} · {wpis.opis} · dostępne {formatuj_kwote(wpis.dostepny)} zł",
                wpis.id,
            )

        self._pole_przychod = QLineEdit()
        self._pole_przychod.setPlaceholderText("0,00")
        self._pole_przychod.setText("0,00")

        formularz = QFormLayout()
        formularz.addRow("Data zbycia:", self._data_zbycia)
        formularz.addRow("Przyczyna:", self._przyczyna)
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

    def data_zbycia(self):
        return self._data_zbycia.date().toPython()

    def przyczyna(self) -> str:
        return self._przyczyna.currentData()

    def dokument(self) -> str:
        return self._pole_dokument.text().strip()

    def wpis_kpir_id(self) -> int | None:
        """Id wpisu KPiR faktury z listy; `None` przy sprzedaży bez faktury z programu."""
        return self._wpis_faktury.currentData()

    def przychod(self):
        """`Decimal` gotowy z `core.kwoty.parsuj_kwote` — patrz
        `PrzyjmijSrodekDialog.wartosc_poczatkowa` wyżej."""
        return parsuj_kwote(self._pole_przychod.text())


class UzupelnijDaneJpkStDialog(QDialog):
    """Formularz metadanych JPK_ST(1) brakujących u środków przyjętych
    przed migracją 0022. Puste pole = „nie zmieniaj" — dokładnie
    zachowanie `kpir.srodki_trwale.uzupelnij_dane_jpk_st` (`None` nie jest
    „wyczyść"), więc formularz nie musi znać obecnych wartości, żeby ich
    nie nadpisać pustką."""

    _BRAK = "— nie zmieniaj —"

    def __init__(self, srodek: WierszSrodkaTrwalego, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Metadane JPK_ST — {srodek.nazwa}")

        self._rodzaj = QComboBox()
        self._rodzaj.addItem(self._BRAK, None)
        for kod, opis in RODZAJE_SKLADNIKA.items():
            self._rodzaj.addItem(opis, kod)

        self._sposob = QComboBox()
        self._sposob.addItem(self._BRAK, None)
        for kod, opis in SPOSOBY_NABYCIA.items():
            self._sposob.addItem(opis, kod)

        self._pole_data_nabycia = QLineEdit()
        self._pole_data_nabycia.setPlaceholderText("RRRR-MM-DD (opcjonalnie)")

        self._pole_dokument = QLineEdit()
        self._pole_dokument.setPlaceholderText("np. Faktura VAT nr … (opcjonalnie)")

        formularz = QFormLayout()
        formularz.addRow("Rodzaj składnika:", self._rodzaj)
        formularz.addRow("Sposób nabycia:", self._sposob)
        formularz.addRow("Data nabycia:", self._pole_data_nabycia)
        formularz.addRow("Dokument przyjęcia:", self._pole_dokument)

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

    def data_nabycia_tekst(self) -> str:
        return self._pole_data_nabycia.text().strip()

    def dokument_przyjecia(self) -> str:
        return self._pole_dokument.text().strip()
