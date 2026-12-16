"""Ekran „Wspólnicy spółki cywilnej”: wspólnicy z udziałem L/M i formą opodatkowania, dopisanie
wspólnika oraz zaliczki PIT wspólników za miesiąc.

Ekran widzi tylko spółka cywilna (nawigacja w `gui/okno_glowne.py`, pozycja z `formy=TYLKO_SPOLKA_CYWILNA`).
Niczego nie liczy: wpis, odmowy i zaliczki idą z adapterów `gui.polecenia`, ten sam co strona i CLI.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import NakladkaZajetosci, naglowek_ekranu
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka

_POL_WSPOLNICY = "wspolnicy_spolki.lista"
_POL_DODAJ = "wspolnicy_spolki.dodaj"
_POL_ZALICZKI = "wspolnicy_spolki.zaliczki"
_POL_POLICZ = "wspolnicy_spolki.policz"


def _udzial(wspolnik: uslugi_spolka.Wspolnik) -> str:
    return f"{wspolnik.udzial.numerator}/{wspolnik.udzial.denominator}"


class EkranWspolnicySpolki(QWidget):
    def __init__(self, cfg: Konfiguracja, watek, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)
        self._zaslona = NakladkaZajetosci(self)

        self._naglowek = naglowek_ekranu("Wspólnicy spółki cywilnej")
        self._etykieta = QLabel(
            "Dochód spółki dzielą wspólnicy według udziałów. Udział wpisujesz jako ułamek L/M, "
            "a udziały wszystkich wspólników muszą sumować się do 1. Zaliczki liczy się tylko przy "
            "udziałach sumujących się do 1 i tylko dla wspólników na liniowym."
        )
        self._etykieta.setWordWrap(True)

        self._lista = QPlainTextEdit()
        self._lista.setReadOnly(True)

        self._nazwa = QLineEdit()
        self._nazwa.setPlaceholderText("Imię i nazwisko albo nazwa wspólnika")
        self._udzial = QLineEdit()
        self._udzial.setPlaceholderText("np. 1/2")
        self._forma = QComboBox()
        for forma in uslugi_spolka.FORMY_OPODATKOWANIA:
            self._forma.addItem(forma, userData=forma)
        self._przycisk_dodaj = QPushButton("Dopisz wspólnika")
        self._przycisk_dodaj.setProperty("rola", "glowny")

        self._miesiac = QLineEdit()
        self._miesiac.setPlaceholderText("RRRR-MM, np. 2027-01")
        self._przycisk_pokaz = QPushButton("Pokaż zaliczki")
        self._przycisk_policz = QPushButton("Policz zaliczki za miesiąc")

        self._zaliczki = QPlainTextEdit()
        self._zaliczki.setReadOnly(True)

        wpis = QHBoxLayout()
        wpis.addWidget(QLabel("Nazwa:"))
        wpis.addWidget(self._nazwa)
        wpis.addWidget(QLabel("Udział:"))
        wpis.addWidget(self._udzial)
        wpis.addWidget(QLabel("Forma:"))
        wpis.addWidget(self._forma)
        wpis.addWidget(self._przycisk_dodaj)

        miesiac = QHBoxLayout()
        miesiac.addWidget(QLabel("Miesiąc:"))
        miesiac.addWidget(self._miesiac)
        miesiac.addWidget(self._przycisk_pokaz)
        miesiac.addWidget(self._przycisk_policz)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._etykieta)
        uklad.addWidget(QLabel("Wspólnicy:"))
        uklad.addWidget(self._lista)
        uklad.addLayout(wpis)
        uklad.addLayout(miesiac)
        uklad.addWidget(QLabel("Zaliczki wspólników za wybrany miesiąc:"))
        uklad.addWidget(self._zaliczki)

        self._przycisk_dodaj.clicked.connect(self._dodaj)
        self._przycisk_pokaz.clicked.connect(self.odswiez_zaliczki)
        self._przycisk_policz.clicked.connect(self._policz)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for pole in (_POL_WSPOLNICY, _POL_DODAJ, _POL_ZALICZKI, _POL_POLICZ):
            router.zarejestruj(pole, self._blad)

    # --- zlecenia ---

    def showEvent(self, zdarzenie) -> None:  # noqa: N802 — nazwa Qt
        super().showEvent(zdarzenie)
        self.odswiez_liste()

    def odswiez_liste(self) -> None:
        self._zaslona.pokaz("Czytanie wspólników…")
        self._kontekst.wyslij(self._watek, _POL_WSPOLNICY, polecenia.wspolnicy_spolki)

    def odswiez_zaliczki(self) -> None:
        self._zaslona.pokaz("Czytanie zaliczek…")
        self._kontekst.wyslij(self._watek, _POL_ZALICZKI, polecenia.zaliczki_wspolnikow, self._miesiac.text().strip())

    def _dodaj(self) -> None:
        self._zaslona.pokaz("Dopisywanie wspólnika…")
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ,
            polecenia.dodaj_wspolnika_spolki,
            nazwa=self._nazwa.text().strip(),
            udzial=self._udzial.text().strip(),
            forma_opodatkowania=self._forma.currentData(),
            opis="Dopisanie wspólnika spółki cywilnej",
        )

    def _policz(self) -> None:
        self._zaslona.pokaz("Liczenie zaliczek…")
        self._kontekst.wyslij(
            self._watek,
            _POL_POLICZ,
            polecenia.policz_zaliczki_wspolnikow,
            miesiac=self._miesiac.text().strip(),
            opis=f"Zaliczki wspólników za {self._miesiac.text().strip()}",
        )

    # --- odpowiedzi ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._zaslona.ukryj()
        if id_polecenia == _POL_WSPOLNICY:
            self._pokaz_wspolnikow(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_DODAJ:
            self._nazwa.clear()
            self._udzial.clear()
            self.odswiez_liste()
        elif id_polecenia == _POL_ZALICZKI:
            self._pokaz_zaliczki(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_POLICZ:
            self.odswiez_zaliczki()

    def _pokaz_wspolnikow(self, wspolnicy: tuple[uslugi_spolka.Wspolnik, ...]) -> None:
        if not wspolnicy:
            self._lista.setPlainText("Spółka nie ma jeszcze wspólników. Dopisz ich poniżej.")
            return
        self._lista.setPlainText(
            "\n".join(f"{w.nazwa}: udział {_udzial(w)}, {w.forma_opodatkowania}" for w in wspolnicy)
        )

    def _pokaz_zaliczki(self, zaliczki: tuple[uslugi_spolka.ZaliczkaWspolnika, ...]) -> None:
        if not zaliczki:
            self._zaliczki.setPlainText(f"Za {self._miesiac.text().strip()} nie ma zapisanych zaliczek wspólników.")
            return
        self._zaliczki.setPlainText(
            "\n".join(
                f"{z.nazwa} (udział {z.udzial.numerator}/{z.udzial.denominator}): "
                f"dochód udziału {formatuj_kwote(z.dochod_udzialu)} zł, "
                f"zaliczka za miesiąc {formatuj_kwote(z.zaliczka)} zł"
                for z in zaliczki
            )
        )

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._zaslona.ukryj()
        pokaz_blad_domenowy(self, wyjatek)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._nazwa.clear()
        self._udzial.clear()
        self._lista.setPlainText("")
        self._zaliczki.setPlainText("")
        self._zaslona.ukryj()
