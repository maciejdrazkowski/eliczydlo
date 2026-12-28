"""Ekran „Wspólnicy spółki cywilnej”: wspólnicy z udziałem L/M, formą opodatkowania i okresem obowiązywania,
dopisanie wspólnika, poprawka i zakończenie udziału oraz zaliczki PIT wspólników za miesiąc.

Ekran widzi tylko spółka cywilna (nawigacja w `gui/okno_glowne.py`, pozycja z `formy=TYLKO_SPOLKA_CYWILNEJ`).
Niczego nie liczy: wpis, odmowy i zaliczki idą z adapterów `gui.polecenia`, ten sam co strona i CLI.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy, potwierdz_nieodwracalne
from eliczydlo.gui.powloka import NakladkaZajetosci, naglowek_ekranu
from eliczydlo.gui.uklady import RzadZawijany, uklad_przewijany
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka

_POL_WSPOLNICY = "wspolnicy_spolki.lista"
_POL_DODAJ = "wspolnicy_spolki.dodaj"
_POL_POPRAW = "wspolnicy_spolki.popraw"
_POL_ZAKONCZ = "wspolnicy_spolki.zakoncz"
_POL_USUN = "wspolnicy_spolki.usun"
_POL_ZALICZKI = "wspolnicy_spolki.zaliczki"
_POL_UWAGA_KPIR = "wspolnicy_spolki.uwaga_kpir"
_POL_POLICZ = "wspolnicy_spolki.policz"
_POL_COFNIJ = "wspolnicy_spolki.cofnij"
_POL_SKLADKI_ZAPISZ = "wspolnicy_spolki.skladki_zapisz"
_POL_SKLADKI_LISTA = "wspolnicy_spolki.skladki_lista"


def _udzial(wspolnik: uslugi_spolka.Wspolnik) -> str:
    return f"{wspolnik.udzial.numerator}/{wspolnik.udzial.denominator}"


def _okres(wspolnik: uslugi_spolka.Wspolnik) -> str:
    od = "brak (popraw wpis)" if wspolnik.obowiazuje_od is None else wspolnik.obowiazuje_od.isoformat()
    do = "bez końca" if wspolnik.obowiazuje_do is None else wspolnik.obowiazuje_do.isoformat()
    return f"od {od}, do {do}"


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
            "z datą, od kiedy obowiązuje. Udziały wspólników obowiązujących w tym samym czasie muszą sumować się do 1. "
            "Zaliczki liczy się tylko, gdy zestaw wspólników nie zmienia się w roku, i tylko dla wspólników na liniowym."
        )
        self._etykieta.setWordWrap(True)

        self._lista = QPlainTextEdit()
        self._lista.setReadOnly(True)
        self._wspolnicy_po_id: dict[int, uslugi_spolka.Wspolnik] = {}

        self._nazwa = QLineEdit()
        self._nazwa.setPlaceholderText("Imię i nazwisko albo nazwa wspólnika")
        self._udzial = QLineEdit()
        self._udzial.setPlaceholderText("np. 1/2")
        # Długie nazwy form i wspólników: minimum listy to 20 znaków, a nie najdłuższa pozycja.
        self._forma = QComboBox()
        self._forma.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._forma.setMinimumContentsLength(20)
        self._forma.addItem("wybierz formę", userData="")
        for forma in uslugi_spolka.FORMY_OPODATKOWANIA:
            self._forma.addItem(forma, userData=forma)
        self._od = QLineEdit()
        self._od.setObjectName("wspolnik_od")
        self._od.setPlaceholderText("od, RRRR-MM-DD")
        self._przycisk_dodaj = QPushButton("Dopisz wspólnika")
        self._przycisk_dodaj.setProperty("rola", "glowny")

        self._wybor = QComboBox()
        self._wybor.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._wybor.setMinimumContentsLength(20)
        self._wybor.setObjectName("wspolnik_wybor")
        self._popraw_udzial = QLineEdit()
        self._popraw_udzial.setPlaceholderText("np. 1/3")
        self._popraw_forma = QComboBox()
        self._popraw_forma.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._popraw_forma.setMinimumContentsLength(20)
        self._popraw_forma.addItem("wybierz formę", userData="")
        for forma in uslugi_spolka.FORMY_OPODATKOWANIA:
            self._popraw_forma.addItem(forma, userData=forma)
        self._popraw_od = QLineEdit()
        self._popraw_od.setObjectName("wspolnik_popraw_od")
        self._popraw_od.setPlaceholderText("od, RRRR-MM-DD")
        self._do = QLineEdit()
        self._do.setObjectName("wspolnik_do")
        self._do.setPlaceholderText("do, RRRR-MM-DD (puste przy zakończeniu odmawia)")
        self._bez_konca = QCheckBox("udział bez końca")
        self._bez_konca.setObjectName("wspolnik_bez_konca")
        self._komunikat = QLabel("")
        self._przycisk_popraw = QPushButton("Popraw wybranego")
        self._przycisk_zakoncz = QPushButton("Zakończ wybranego")
        self._przycisk_usun = QPushButton("Usuń wybranego (pomyłka)")

        self._miesiac = QLineEdit()
        self._miesiac.setPlaceholderText("RRRR-MM, np. 2027-01")
        self._przycisk_pokaz = QPushButton("Pokaż zaliczki")
        self._przycisk_policz = QPushButton("Policz zaliczki za miesiąc")
        self._przycisk_cofnij = QPushButton("Cofnij zaliczki za miesiąc")
        self._skladki_spoleczne = QLineEdit()
        self._skladki_spoleczne.setObjectName("wspolnik_skladki_spoleczne")
        self._skladki_spoleczne.setPlaceholderText("społeczne za miesiąc, zł, np. 1234,56")
        self._skladki_zdrowotna = QLineEdit()
        self._skladki_zdrowotna.setObjectName("wspolnik_skladki_zdrowotna")
        self._skladki_zdrowotna.setPlaceholderText("zdrowotna za miesiąc, zł (0 też wpisz)")
        self._przycisk_skladki_zapisz = QPushButton("Zapisz składki wybranego za miesiąc")
        self._przycisk_skladki_lista = QPushButton("Pokaż składki wybranego za rok")

        self._uwaga_kpir = QLabel("")
        self._uwaga_kpir.setWordWrap(True)
        self._zaliczki = QPlainTextEdit()
        self._zaliczki.setReadOnly(True)

        wpis = RzadZawijany()
        wpis.addWidget(QLabel("Nazwa:"))
        wpis.addWidget(self._nazwa)
        wpis.addWidget(QLabel("Udział:"))
        wpis.addWidget(self._udzial)
        wpis.addWidget(QLabel("Forma:"))
        wpis.addWidget(self._forma)
        wpis.addWidget(QLabel("Od:"))
        wpis.addWidget(self._od)
        wpis.addWidget(self._przycisk_dodaj)

        poprawka = RzadZawijany()
        poprawka.addWidget(QLabel("Wspólnik:"))
        poprawka.addWidget(self._wybor)
        poprawka.addWidget(QLabel("Udział:"))
        poprawka.addWidget(self._popraw_udzial)
        poprawka.addWidget(QLabel("Forma:"))
        poprawka.addWidget(self._popraw_forma)
        poprawka.addWidget(QLabel("Od:"))
        poprawka.addWidget(self._popraw_od)
        poprawka.addWidget(QLabel("Do:"))
        poprawka.addWidget(self._do)
        poprawka.addWidget(self._bez_konca)
        poprawka.addWidget(self._przycisk_popraw)
        poprawka.addWidget(self._przycisk_zakoncz)
        poprawka.addWidget(self._komunikat)
        poprawka.addWidget(self._przycisk_usun)

        miesiac = QHBoxLayout()
        miesiac.addWidget(QLabel("Miesiąc:"))
        miesiac.addWidget(self._miesiac)
        miesiac.addWidget(self._przycisk_pokaz)
        miesiac.addWidget(self._przycisk_policz)
        miesiac.addWidget(self._przycisk_cofnij)

        skladki = RzadZawijany()
        skladki.addWidget(QLabel("Składki wspólnika (wybrany powyżej, miesiąc z pola Miesiąc):"))
        skladki.addWidget(self._skladki_spoleczne)
        skladki.addWidget(self._skladki_zdrowotna)
        skladki.addWidget(self._przycisk_skladki_zapisz)
        skladki.addWidget(self._przycisk_skladki_lista)

        uklad = uklad_przewijany(self)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._etykieta)
        uklad.addWidget(QLabel("Wspólnicy:"))
        uklad.addWidget(self._lista)
        uklad.addLayout(wpis)
        uklad.addLayout(poprawka)
        uklad.addLayout(miesiac)
        uklad.addWidget(QLabel("Zaliczki wspólników za wybrany miesiąc:"))
        uklad.addWidget(self._uwaga_kpir)
        uklad.addWidget(self._zaliczki)

        self._przycisk_dodaj.clicked.connect(self._dodaj)
        self._przycisk_popraw.clicked.connect(self._popraw)
        self._przycisk_zakoncz.clicked.connect(self._zakoncz)
        self._przycisk_usun.clicked.connect(self._usun)
        self._wybor.currentIndexChanged.connect(self._wybrano_wspolnika)
        self._przycisk_pokaz.clicked.connect(self.odswiez_zaliczki)
        self._przycisk_policz.clicked.connect(self._policz)
        self._przycisk_cofnij.clicked.connect(self._cofnij)
        self._przycisk_skladki_zapisz.clicked.connect(self._skladki_zapisz)
        self._przycisk_skladki_lista.clicked.connect(self._skladki_lista)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for pole in (
            _POL_WSPOLNICY,
            _POL_DODAJ,
            _POL_POPRAW,
            _POL_ZAKONCZ,
            _POL_USUN,
            _POL_ZALICZKI,
            _POL_UWAGA_KPIR,
            _POL_POLICZ,
            _POL_COFNIJ,
            _POL_SKLADKI_ZAPISZ,
            _POL_SKLADKI_LISTA,
        ):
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
        self._uwaga_kpir.clear()
        self._kontekst.wyslij(
            self._watek, _POL_UWAGA_KPIR, polecenia.uwaga_zmiany_kpir_wspolnikow, self._miesiac.text().strip()
        )

    def _dodaj(self) -> None:
        self._zaslona.pokaz("Dopisywanie wspólnika…")
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ,
            polecenia.dodaj_wspolnika_spolki,
            nazwa=self._nazwa.text().strip(),
            udzial=self._udzial.text().strip(),
            forma_opodatkowania=self._forma.currentData(),
            obowiazuje_od=self._od.text().strip(),
            opis="Dopisanie wspólnika spółki cywilnej",
        )

    def _popraw(self) -> None:
        wspolnik_id = self._wybor.currentData()
        if wspolnik_id is None:
            return
        self._komunikat.clear()
        self._zaslona.pokaz("Poprawianie wspólnika…")
        self._kontekst.wyslij(
            self._watek,
            _POL_POPRAW,
            polecenia.popraw_wspolnika_spolki,
            wspolnik_id=wspolnik_id,
            udzial=self._popraw_udzial.text().strip(),
            forma_opodatkowania=self._popraw_forma.currentData(),
            obowiazuje_od=self._popraw_od.text().strip(),
            opis="Poprawka wpisu wspólnika spółki cywilnej",
        )

    def _zakoncz(self) -> None:
        wspolnik_id = self._wybor.currentData()
        if wspolnik_id is None:
            return
        self._komunikat.clear()
        self._zaslona.pokaz("Kończenie udziału wspólnika…")
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAKONCZ,
            polecenia.zakoncz_wspolnika_spolki,
            wspolnik_id=wspolnik_id,
            obowiazuje_do=self._do.text().strip(),
            bez_konca=self._bez_konca.isChecked(),
            opis="Zakończenie udziału wspólnika spółki cywilnej",
        )

    def _usun(self) -> None:
        wspolnik_id = self._wybor.currentData()
        if wspolnik_id is None:
            return
        self._komunikat.clear()
        wybrany = self._wspolnicy_po_id.get(wspolnik_id)
        if not potwierdz_nieodwracalne(
            self,
            "Usunąć wpis wspólnika?",
            podtytul="" if wybrany is None else f"Wspólnik: {wybrany.nazwa}",
            skutki=(
                "Wpis zniknie z listy wspólników. Program zapisze w dzienniku wiersz sprzed usunięcia. "
                "Odmówi, gdy wspólnik ma zaliczki zapisane w tym roku."
            ),
            napis_potwierdzenia="Usuń wpis",
        ):
            return
        self._zaslona.pokaz("Usuwanie wspólnika…")
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN,
            polecenia.usun_wspolnika_spolki,
            wspolnik_id=wspolnik_id,
            opis="Usunięcie wpisu wspólnika spółki cywilnej",
        )

    def _skladki_zapisz(self) -> None:
        wspolnik_id = self._wybor.currentData()
        if wspolnik_id is None:
            return
        self._zaslona.pokaz("Zapisywanie składek…")
        self._kontekst.wyslij(
            self._watek,
            _POL_SKLADKI_ZAPISZ,
            polecenia.zapisz_skladki_wspolnika_spolki,
            wspolnik_id=wspolnik_id,
            miesiac=self._miesiac.text().strip(),
            spoleczne=self._skladki_spoleczne.text().strip(),
            zdrowotna=self._skladki_zdrowotna.text().strip(),
            opis="Składki wspólnika spółki cywilnej za miesiąc",
        )

    def _skladki_lista(self) -> None:
        wspolnik_id = self._wybor.currentData()
        if wspolnik_id is None:
            return
        self._zaslona.pokaz("Czytanie składek…")
        self._kontekst.wyslij(
            self._watek,
            _POL_SKLADKI_LISTA,
            polecenia.skladki_wspolnika_spolki,
            wspolnik_id=wspolnik_id,
            rok=self._miesiac.text().strip()[:4],
            opis="Składki wspólnika spółki cywilnej za rok",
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

    def _cofnij(self) -> None:
        self._zaslona.pokaz("Cofanie zaliczek…")
        self._kontekst.wyslij(
            self._watek,
            _POL_COFNIJ,
            polecenia.cofnij_zaliczki_wspolnikow,
            miesiac=self._miesiac.text().strip(),
            opis=f"Cofnięcie zaliczek wspólników za {self._miesiac.text().strip()}",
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
            self._od.clear()
            # Forma wraca do "wybierz formę", żeby następny wspólnik nie dziedziczył poprzedniego wyboru.
            self._forma.setCurrentIndex(0)
            self.odswiez_liste()
        elif id_polecenia in (_POL_POPRAW, _POL_ZAKONCZ, _POL_USUN):
            self._komunikat.clear()
            if id_polecenia == _POL_ZAKONCZ:
                # Bez końca wspólnik wraca z `obowiazuje_do` puste: inny komunikat niż przy zakończeniu datą.
                if wynik.obowiazuje_do is None:  # type: ignore[attr-defined]
                    self._komunikat.setText(f"Usunięto koniec udziału wspólnika {wynik.nazwa}.")  # type: ignore[attr-defined]
                else:
                    self._komunikat.setText(f"Zakończono udział wspólnika {wynik.nazwa}.")  # type: ignore[attr-defined]
            self._do.clear()
            self._bez_konca.setChecked(False)
            self.odswiez_liste()
        elif id_polecenia == _POL_ZALICZKI:
            self._pokaz_zaliczki(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_UWAGA_KPIR:
            self._uwaga_kpir.setText(wynik if isinstance(wynik, str) else "")
        elif id_polecenia == _POL_SKLADKI_ZAPISZ:
            self._skladki_spoleczne.clear()
            self._skladki_zdrowotna.clear()
            self._skladki_lista()
        elif id_polecenia == _POL_SKLADKI_LISTA:
            self._pokaz_skladki(wynik)  # type: ignore[arg-type]
        elif id_polecenia in (_POL_POLICZ, _POL_COFNIJ):
            self.odswiez_zaliczki()

    def _wybrano_wspolnika(self, _indeks: int) -> None:
        """Poprawka pokazuje dane wybranego wspólnika, żeby forma i daty nie wróciły po cichu do wartości domyślnych."""
        self._komunikat.clear()
        w = self._wspolnicy_po_id.get(self._wybor.currentData())
        if w is None:
            self._popraw_udzial.clear()
            self._popraw_forma.setCurrentIndex(0)
            self._popraw_od.clear()
            return
        self._popraw_udzial.setText(_udzial(w))
        self._popraw_forma.setCurrentIndex(self._popraw_forma.findData(w.forma_opodatkowania))
        self._popraw_od.setText("" if w.obowiazuje_od is None else w.obowiazuje_od.isoformat())

    def _pokaz_wspolnikow(self, wspolnicy: tuple[uslugi_spolka.Wspolnik, ...]) -> None:
        # Odświeżenie listy nie może po cichu przenieść wyboru na innego wspólnika: kwoty wpisane dla
        # wybranego poszłyby wtedy na cudzy wpis. Wybór wraca po id, a gdy wspólnik zniknął, wybiera się pierwszy.
        poprzedni = self._wybor.currentData()
        self._wspolnicy_po_id = {w.id: w for w in wspolnicy}
        self._wybor.blockSignals(True)
        self._wybor.clear()
        for w in wspolnicy:
            self._wybor.addItem(f"{w.nazwa}, nr {w.id}, {_okres(w)}", userData=w.id)
        indeks = self._wybor.findData(poprzedni) if poprzedni is not None else -1
        if indeks < 0 and wspolnicy:
            indeks = 0
        self._wybor.setCurrentIndex(indeks)
        self._wybor.blockSignals(False)
        if self._wybor.currentData() != poprzedni:
            # Kwoty składek i data „Do” należały do poprzedniego wspólnika, więc nie idą za nowym wyborem.
            self._do.clear()
            self._bez_konca.setChecked(False)
            self._skladki_spoleczne.clear()
            self._skladki_zdrowotna.clear()
            self._wybrano_wspolnika(indeks)
        if not wspolnicy:
            self._lista.setPlainText("Spółka nie ma jeszcze wspólników. Dopisz ich poniżej.")
            return
        self._lista.setPlainText(
            "\n".join(f"{w.nazwa}: udział {_udzial(w)}, {w.forma_opodatkowania}, {_okres(w)}" for w in wspolnicy)
        )

    def _pokaz_skladki(self, skladki: tuple[uslugi_spolka.SkladkiWspolnika, ...]) -> None:
        if not skladki:
            self._zaliczki.setPlainText(f"Za {self._miesiac.text().strip()[:4]} nie ma wpisanych składek tego wspólnika.")
            return
        self._zaliczki.setPlainText(
            "\n".join(
                f"{s.miesiac}: społeczne {formatuj_kwote(s.spoleczne)} zł, zdrowotna {formatuj_kwote(s.zdrowotna)} zł"
                for s in skladki
            )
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
            + "\n"
            + "\n".join(f"{z.nazwa}: {z.opis_odliczen}" for z in zaliczki)
        )

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._zaslona.ukryj()
        pokaz_blad_domenowy(self, wyjatek)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._nazwa.clear()
        self._udzial.clear()
        self._od.clear()
        self._do.clear()
        self._bez_konca.setChecked(False)
        self._wybor.clear()
        self._popraw_udzial.clear()
        self._popraw_od.clear()
        self._komunikat.clear()
        self._lista.setPlainText("")
        self._zaliczki.setPlainText("")
        # Uwaga dotyczy zaliczek poprzedniej spółki, więc nie może zostać przy nowym podmiocie.
        self._uwaga_kpir.clear()
        self._zaslona.ukryj()
