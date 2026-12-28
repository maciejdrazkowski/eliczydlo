"""Ekran „Rozliczenie miesiąca — Podsumowanie".

Tekst miesiąca prostym językiem: te same zdania co wiersz poleceń
(`podsumowanie miesiac`), strona (`/podsumowanie`) i PDF (`podsumowanie
pdf`), bo wszystkie cztery powłoki pokazują napis z
`DanePodsumowania.tekst`, który buduje `uslugi.podsumowanie
.tekst_podsumowania` z funkcji domenowych. Ekran NIE liczy i NIE
przerabia niczego: odczyt idzie adapterem `pobierz_podsumowanie`, PDF
adapterem `zapisz_podsumowanie_pdf` (plik w
`20_BIEZACE/<rok>/podsumowania/`, wpis w dzienniku zdarzeń), e-mail
adapterem `wyslij_podsumowanie_email` na liście
`WYMAGAJA_POTWIERDZENIA` — dialog odbiorców jest tym potwierdzeniem
(ten sam kształt co wysyłka faktury e-mailem na ekranie Faktur).

Czego ten ekran NIE robi:

* Nie daje edytować tekstu — napis jest wyliczony, a ręczna korekta
  twierdziłaby o liczbach coś, czego program nie policzył. Drobny
  dopisek do listu ma pole „Treść" w dialogu wysyłki.
* Nie wybiera miejsca zapisu PDF — ścieżkę ustala warstwa usług na
  wzór przelewów QR i wydruków; okno pokazuje ją w komunikacie po
  zapisie (ten sam wzór co `EkranPlatnosciMiesiaca._pokaz_kod_qr`).
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.dialogi_faktury import _ROZDZIELACZE_ODBIORCOW
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    Karta,
    NakladkaZajetosci,
    PustyStan,
    naglowek_ekranu,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu
from eliczydlo.uslugi import podsumowanie as uslugi_podsumowanie
from eliczydlo.uslugi.podsumowanie import DanePodsumowania

_POL_DANE = "podsumowanie_dane"
_POL_PDF = "podsumowanie_pdf"
_POL_EMAIL = "podsumowanie_email"


class PodsumowanieMailaDialog(QDialog):
    """Zbiera odbiorców i opcjonalny dopisek PRZED zleceniem wysyłki
    (`polecenia.wyslij_podsumowanie_email`). Anulowanie nie zleca
    niczego; przycisk „Wyślij" jest nieaktywny, dopóki pole odbiorców
    jest puste, bo list bez adresata to odmowa usługi, nie operacja."""

    def __init__(self, okres: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Wyślij podsumowanie miesiąca {okres} e-mailem")

        self._pole_odbiorcy = QLineEdit()
        self._pole_odbiorcy.setPlaceholderText("wlasciciel@example.test, ksiegowa@example.test")
        self._pole_dopisek = QPlainTextEdit()
        self._pole_dopisek.setPlaceholderText(
            "Domyślnie list niesie sam tekst podsumowania (PDF w załączniku)."
        )

        formularz = QFormLayout()
        formularz.addRow("Odbiorcy:", self._pole_odbiorcy)
        formularz.addRow("Dopisek:", self._pole_dopisek)

        self._przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        przycisk_wyslij = self._przyciski.button(QDialogButtonBox.StandardButton.Ok)
        przycisk_wyslij.setText("Wyślij e-mailem")
        przycisk_wyslij.setProperty("rola", "glowny")
        self._przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        self._przyciski.accepted.connect(self.accept)
        self._przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            QLabel(f"Podsumowanie miesiąca {okres} wyśle wątek roboczy z PDF w załączniku.")
        )
        uklad.addLayout(formularz)
        uklad.addWidget(self._przyciski)

        self._pole_odbiorcy.textChanged.connect(self._sprawdz_kompletnosc)
        self._sprawdz_kompletnosc()

    def _sprawdz_kompletnosc(self, *_a: object) -> None:
        self._przyciski.button(QDialogButtonBox.StandardButton.Ok).setEnabled(
            bool(self.odbiorcy())
        )

    def odbiorcy(self) -> tuple[str, ...]:
        """Ten sam podział listy co pole strony (`uslugi.mail._odbiorcy`
        sprawdza adresy dopiero przed połączeniem)."""
        return tuple(a for a in _ROZDZIELACZE_ODBIORCOW.split(self._pole_odbiorcy.text()) if a)

    def dopisek(self) -> str | None:
        napis = self._pole_dopisek.toPlainText().strip()
        return napis or None


class EkranPodsumowanieMiesiaca(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._dane: DanePodsumowania | None = None

        self._naglowek = naglowek_ekranu("Rozliczenie miesiąca — Podsumowanie")

        self._pole_okres = QLineEdit()
        self._pole_okres.setPlaceholderText("RRRR-MM")
        self._przycisk_pokaz = QPushButton("Pokaż")
        self._przycisk_pokaz.clicked.connect(self._pokaz)

        pasek_okres = QHBoxLayout()
        pasek_okres.addWidget(QLabel("Okres:"))
        pasek_okres.addWidget(self._pole_okres)
        pasek_okres.addWidget(self._przycisk_pokaz)
        pasek_okres.addStretch()

        self._baner = QLabel("Podaj okres (RRRR-MM) i kliknij „Pokaż”.")
        self._baner.setWordWrap(True)

        # Tekst czytany, nie edytowalny — patrz docstring modułu.
        self._tekst = QPlainTextEdit()
        self._tekst.setReadOnly(True)

        self._przycisk_pdf = QPushButton("Zapisz PDF")
        self._przycisk_pdf.setEnabled(False)
        self._przycisk_pdf.clicked.connect(self._zapisz_pdf)
        self._przycisk_email = QPushButton("Wyślij e-mailem")
        self._przycisk_email.setEnabled(False)
        self._przycisk_email.clicked.connect(self._wyslij_email)

        pasek_akcji = QHBoxLayout()
        pasek_akcji.addWidget(self._przycisk_pdf)
        pasek_akcji.addWidget(self._przycisk_email)
        pasek_akcji.addStretch()

        self._karta_podsumowania = Karta("Podsumowanie")
        self._karta_podsumowania.dodaj(self._baner)
        self._karta_podsumowania.dodaj(self._tekst, 1)
        self._karta_podsumowania.uklad.addLayout(pasek_akcji)

        self._pusty_stan = PustyStan(
            STAN_INFORMACJA,
            "pusty-dokumenty",
            "Pierwsze uruchomienie",
            "Brak danych na ekranie „Podsumowanie”.",
            "To nie jest pusty tekst. Wpisz okres (RRRR-MM) powyżej i "
            "naciśnij „Pokaż”, żeby zobaczyć kwoty miesiąca, podatki i "
            "składki do zapłaty, zmiany wobec poprzedniego miesiąca i "
            "sprawy ze Skrzynki pracy.",
        )
        przycisk_pusty_cta = QPushButton("Wpisz okres, aby zacząć")
        przycisk_pusty_cta.clicked.connect(self._pole_okres.setFocus)
        self._pusty_stan.dodaj_przycisk(przycisk_pusty_cta, glowny=True)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._naglowek)
        uklad.addLayout(pasek_okres)
        uklad.addWidget(self._pusty_stan)
        uklad.addWidget(self._karta_podsumowania, 1)

        self._zajetosc = NakladkaZajetosci(self)

        self._pokazano_wyniki(False)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for id_polecenia in (_POL_DANE, _POL_PDF, _POL_EMAIL):
            router.zarejestruj(id_polecenia, self._blad)

    def _pokazano_wyniki(self, pokazano: bool) -> None:
        self._pusty_stan.setVisible(not pokazano)
        self._karta_podsumowania.setVisible(pokazano)

    # --- pobieranie danych ---

    def _okres(self) -> str | None:
        okres = self._pole_okres.text().strip()
        if not okres:
            QMessageBox.warning(self, "Brak danych", "Podaj okres (RRRR-MM).")
            return None
        return okres

    def ustaw_okres(self, okres: str) -> None:
        """Miesiąc z nagłówka programu wchodzi do pola okresu. Nic nie czyta: odczyt zleca `odswiez`."""
        self._pole_okres.setText(okres)

    def odswiez(self) -> None:
        """Czyta podsumowanie od nowa za okres z pola: po wejściu na ekran, po zapisie w innym ekranie i po odswieżeniu kopii.
        Pole bez okresu albo ekran w trakcie pracy zostają bez zmian."""
        # Zajętość pokazuje „Pokaż”: przycisk PDF jest wyłączony także przed pierwszym odczytem, więc nie nadaje się na bramkę.
        if not self._pole_okres.text().strip() or not self._przycisk_pokaz.isEnabled():
            return
        self._pokaz()

    def _pokaz(self) -> None:
        okres = self._okres()
        if okres is None:
            return
        self._dane = None
        self._pokazano_wyniki(True)
        self._ustaw_zajety(True)
        self._baner.setText(f"Składanie podsumowania za {okres}…")
        self._kontekst.wyslij(
            self._watek, _POL_DANE, polecenia.pobierz_podsumowanie, okres
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        # Neutralny tekst jak przy starcie ekranu — zdanie „nic nie czeka"
        # twierdziłoby o danych, które jeszcze nie przyszły dla nowego
        # podmiotu (patrz `_podmiot_zmieniony` ekranu Płatności).
        self._dane = None
        self._baner.setText("Podaj okres (RRRR-MM) i kliknij „Pokaż”.")
        self._tekst.setPlainText("")
        # Odpowiedź w locie po zmianie podmiotu ginie w `PowlokaEkranu`
        # (rewizja się zmieniła) — nic już nie zdejmie zasłony za nas.
        self._ustaw_zajety(False)
        self._pokazano_wyniki(False)
        self._ustaw_stan_przyciskow()

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_DANE:
            self._ustaw_zajety(False)
            self._pokaz_podsumowanie(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_PDF:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Podsumowanie zapisane",
                f"Zapisano: {wynik}\n\n"
                "Dowodem zapisu jest wpis podsumowanie_pdf_zapisane "
                "w dzienniku zdarzeń.",
            )
        elif id_polecenia == _POL_EMAIL:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self, "Podsumowanie wysłane", uslugi_podsumowanie.opis_wysylki(wynik)  # type: ignore[arg-type]
            )

    def _pokaz_podsumowanie(self, dane: DanePodsumowania) -> None:
        self._dane = dane
        self._tekst.setPlainText(dane.tekst)
        self._baner.setText(dane.baner)
        self._ustaw_stan_przyciskow()

    def _zapisz_pdf(self) -> None:
        if self._dane is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PDF,
            polecenia.zapisz_podsumowanie_pdf,
            self._dane.okres,
            opis=f"Zapis PDF podsumowania miesiąca {self._dane.okres}.",
        )

    def _wyslij_email(self) -> None:
        dane = self._dane
        if dane is None:
            return
        dialog = PodsumowanieMailaDialog(dane.okres, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        odbiorcy = dialog.odbiorcy()
        if not odbiorcy:
            return
        self._ustaw_zajety(True)
        # List wychodzi poza księgę — polecenie z `WYMAGAJA_POTWIERDZENIA`;
        # potwierdzeniem jest dialog, który właściciel właśnie kliknął.
        self._kontekst.wyslij(
            self._watek,
            _POL_EMAIL,
            potwierdzone_w_dialogu(self._watek, polecenia.wyslij_podsumowanie_email),
            dane.okres,
            odbiorcy,
            opis=f"Wysyłka podsumowania miesiąca {dane.okres} e-mailem",
            tresc=dialog.dopisek(),
        )

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        if id_polecenia == _POL_DANE:
            # Widok sprzed błędu MUSI zniknąć: tekst z zaległego zlecenia
            # to nie „sprawdzone i puste" ani „aktualny wynik" — kreska
            # jest nieznajomością (patrz `_blad` ekranu Wyliczeń).
            self._dane = None
            self._tekst.setPlainText("")
            self._pokazano_wyniki(False)
            self._ustaw_stan_przyciskow()
        pokaz_blad_domenowy(self, wyjatek)

    # --- stan przycisków ---

    def _ustaw_stan_przyciskow(self, zajety: bool = False) -> None:
        self._przycisk_pokaz.setEnabled(not zajety)
        self._pole_okres.setEnabled(not zajety)
        mozna_dzialac = not zajety and self._dane is not None
        self._przycisk_pdf.setEnabled(mozna_dzialac)
        self._przycisk_email.setEnabled(mozna_dzialac)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._ustaw_stan_przyciskow(zajety)
        if zajety:
            self._zajetosc.pokaz("Pracuję…")
        else:
            self._zajetosc.ukryj()
