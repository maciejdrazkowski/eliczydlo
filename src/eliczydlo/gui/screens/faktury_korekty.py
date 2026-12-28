"""Ekran „Korekta faktury” (FV, ZAL i ROZ) dla KPiR i spółki.

Korekta idzie przez ten sam adapter co strona i CLI (`klienci.polecenia
.koryguj_fakture_z_formularza`), w wątku roboczym. Tor księgowy wybiera adapter
(`prowadzi_ksiegi_handlowe`), więc ekran nie zna toru. Ekran nie zna kwot
(`Decimal` zakazany w `gui/`): przekazuje napisy formularza, a parsowanie i
odmowę robi usługa. Odmowa braku statusu „przyjęta w KSeF” pada w usłudze PRZED
numerem korekty.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QWidget,
)

from eliczydlo.bledy import WynikNierozstrzygniety
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from PySide6.QtWidgets import QMessageBox

from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy, potwierdz_nieodwracalne
from eliczydlo.gui.powloka import naglowek_ekranu
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.uklady import uklad_przewijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu
from eliczydlo.uslugi.faktury import WynikWystawieniaIZaksiegowania, zastrzezenie_po_wysylce
from eliczydlo.uslugi.ksiegi_dokumenty import WynikWystawieniaIZadekretowania

_POL_KORYGUJ = "faktury_korekty_koryguj"


class EkranFakturyKorekty(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, stan: StanAplikacji, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._stan = stan
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)

        self._naglowek = naglowek_ekranu("Księgowość — Korekta faktury")

        self._numer = QLineEdit()
        self._numer.setPlaceholderText("np. FV/2026/2")
        self._typ = QComboBox()
        # Bez domyślnego wyboru: typ decyduje o okresie VAT i PIT, więc wybiera go człowiek.
        self._typ.addItem("— wybierz typ korekty —", None)
        self._typ.addItem("1 — skutek w dacie ujęcia faktury pierwotnej", 1)
        self._typ.addItem("2 — skutek w dacie wystawienia korekty", 2)
        self._przyczyna = QLineEdit()
        # Tylko przy podwyżce w innym miesiącu niż faktura korygowana; brak wyboru odmawia usługa.
        self._przyczyna_od_wystawienia = QComboBox()
        self._przyczyna_od_wystawienia.addItem("nie dotyczy (korekta nie podwyższa w innym miesiącu)", "")
        self._przyczyna_od_wystawienia.addItem("nie: przyczyna powstała później (podaj datę)", "nie")
        self._przyczyna_od_wystawienia.addItem("tak: przyczyna istniała od wystawienia (korekta z TypKorekty 1)", "tak")
        # Data, w której przyczyna powstała: tylko przy "nie" i innym miesiącu niż korekta (program nie zgaduje).
        self._data_przyczyny = QLineEdit()
        self._data_przyczyny.setPlaceholderText("RRRR-MM-DD (przy „nie”: kiedy przyczyna powstała)")
        self._data_wystawienia = QLineEdit()
        self._data_wystawienia.setPlaceholderText("RRRR-MM-DD")
        self._termin = QLineEdit()
        self._termin.setPlaceholderText("RRRR-MM-DD (FV i ROZ w księgach spółki; FV i ROZ z art. 19a także w JDG)")
        self._pozycje = QPlainTextEdit()
        self._pozycje.setPlaceholderText("LP:NETTO w każdym wierszu, np. 1:900,00 (FV i ROZ)")
        self._kwota_zaplaty = QLineEdit()
        self._kwota_zaplaty.setPlaceholderText("nowa kwota zapłaty brutto (tylko ZAL)")
        self._potwierdzam_9a = QCheckBox("Potwierdzam art. 9a ust. 3 ustawy o PIT: nabywca jest moim pracodawcą (JDG)")

        formularz = QFormLayout()
        formularz.addRow("Numer faktury korygowanej", self._numer)
        formularz.addRow("Typ korekty", self._typ)
        formularz.addRow("Przyczyna korekty", self._przyczyna)
        formularz.addRow("Podwyżka w innym miesiącu: przyczyna od wystawienia", self._przyczyna_od_wystawienia)
        formularz.addRow("Data powstania przyczyny (przy „nie”)", self._data_przyczyny)
        formularz.addRow("Data wystawienia korekty", self._data_wystawienia)
        formularz.addRow("Termin płatności", self._termin)
        formularz.addRow("Pozycje do korekty", self._pozycje)
        formularz.addRow("Nowa kwota zapłaty (ZAL)", self._kwota_zaplaty)
        formularz.addRow("Art. 9a", self._potwierdzam_9a)

        self._przycisk_koryguj = QPushButton("Wystaw korektę")
        self._przycisk_koryguj.clicked.connect(self._koryguj)
        self._komunikat = QLabel("")
        self._komunikat.setWordWrap(True)

        uklad = uklad_przewijany(self)
        uklad.addWidget(self._naglowek)
        uklad.addLayout(formularz)
        uklad.addWidget(self._przycisk_koryguj)
        uklad.addWidget(self._komunikat)
        uklad.addStretch(1)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_KORYGUJ, self._blad)
        #: Numer faktury, której korekta idzie do KSeF (od wysłania do wyniku), i numery faktur, których korekta jest albo
        #: może być w KSeF bez pełnego zapisu. Zbiór, bo udana korekta innej faktury nie zdejmuje blokady z poprzedniej.
        self._numer_w_locie: str | None = None
        self._numery_z_zastrzezeniem: set[str] = set()
        self._numer.textChanged.connect(self._numer_zmieniony)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._komunikat.setText("")
        # Wynik zlecenia opuszczonego podmiotu już tu nie wróci (`przyjmij` go odrzuca), więc nie wolno na niego czekać.
        # Korekta mogła dojść do KSeF, dlatego blokada zostaje dla jej numeru, a nie dla całego ekranu.
        if self._numer_w_locie is not None:
            self._numery_z_zastrzezeniem.add(self._numer_w_locie)
            self._numer_w_locie = None
        self._przycisk_koryguj.setEnabled(self._przycisk_wolny())

    def _koryguj(self) -> None:
        numer = self._numer.text().strip()
        self._komunikat.setText("")
        typ_korekty = self._typ.currentData()
        if typ_korekty not in (1, 2):
            self._komunikat.setText("Wybierz typ korekty: 1 albo 2. Program nie wybiera go za Ciebie.")
            return
        if not potwierdz_nieodwracalne(
            self,
            f"Wysłać korektę faktury {numer} do KSeF?",
            podtytul="Korekta trafi do KSeF i zostanie zaksięgowana. Nie da się jej cofnąć.",
            skutki=f"Program wyśle korektę do {self._stan.ksef_srodowisko.upper()} i zaksięguje różnicę.",
        ):
            return
        pozycje = [linia for linia in self._pozycje.toPlainText().splitlines() if linia.strip()]
        self._przycisk_koryguj.setEnabled(False)
        self._numer_w_locie = numer
        self._kontekst.wyslij(
            self._watek,
            _POL_KORYGUJ,
            potwierdzone_w_dialogu(self._watek, polecenia.koryguj_fakture_z_formularza),
            numer_korygowanej=numer,
            srodowisko=self._stan.ksef_srodowisko,
            pozycje=pozycje or None,
            kwota_zaplaty=self._kwota_zaplaty.text() or None,
            przyczyna=self._przyczyna.text(),
            typ_korekty=typ_korekty,
            data_wystawienia=self._data_wystawienia.text(),
            termin=self._termin.text() or None,
            przyczyna_od_wystawienia={"nie": False, "tak": True}.get(self._przyczyna_od_wystawienia.currentData()),
            data_przyczyny=self._data_przyczyny.text() or None,
            potwierdzono_9a=self._potwierdzam_9a.isChecked(),
            opis=f"Korekta faktury {numer}.",
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Watek rozgłasza wyniki wszystkich poleceń: bez porównania id przyjmij przepuściłoby obce wyniki.
        if id_polecenia != _POL_KORYGUJ or not self._kontekst.przyjmij(id_polecenia):
            return
        # Adapter korekty zwraca jeden z dwóch wyników wystawienia; oba niosą `wystawienie`.
        assert isinstance(wynik, (WynikWystawieniaIZaksiegowania, WynikWystawieniaIZadekretowania))
        wystawienie = wynik.wystawienie
        zastrzezenie = zastrzezenie_po_wysylce(wynik)
        numer = self._numer_w_locie
        self._numer_w_locie = None
        # Korekta jest już w KSeF: ponowne wysłanie tej samej faktury dałoby duplikat, więc przycisk stoi,
        # dopóki numer nie wskaże innej faktury.
        if zastrzezenie is not None and numer is not None:
            self._numery_z_zastrzezeniem.add(numer)
        self._przycisk_koryguj.setEnabled(self._przycisk_wolny())
        linie = [f"Korekta wystawiona: {wystawienie.numer}, status: {wystawienie.status}."]
        if wystawienie.nr_ksef:
            linie.append(f"Numer KSeF: {wystawienie.nr_ksef}.")
        if wystawienie.status == "wyslana":
            linie.append("KSeF jeszcze nie potwierdził przyjęcia korekty.")
        if zastrzezenie is not None:
            linie.insert(0, "Korekta jest w KSeF, ale zapis nie jest pełny. Nie wysyłaj jej ponownie.")
        self._komunikat.setText("\n".join(linie))
        ostrzezenia = [
            *wystawienie.ostrzezenia_bialej_listy,
            *wystawienie.ostrzezenia_bezpieczenstwa,
            *wystawienie.ostrzezenia_vat_ue,
            *wystawienie.ostrzezenia_terminu,
        ]
        if isinstance(wynik, WynikWystawieniaIZaksiegowania) and wynik.ostrzezenie_zapisu:
            ostrzezenia.append(wynik.ostrzezenie_zapisu)
        # Korekta jest już w KSeF, a zapis UPO padł: bez tego zdania użytkownik nie wie o `plik ponow`.
        if wystawienie.ostrzezenie_pliku_upo is not None:
            ostrzezenia.append(f"Plik UPO nie zapisany (wystawienie zostaje): {wystawienie.ostrzezenie_pliku_upo}")
        if ostrzezenia:
            QMessageBox.warning(self, "Korekta wystawiona: ostrzeżenia", "\n\n".join(ostrzezenia))
        if zastrzezenie is not None:
            QMessageBox.warning(self, "Korekta w KSeF: zapis niedokończony", zastrzezenie)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        numer = self._numer_w_locie
        self._numer_w_locie = None
        if isinstance(wyjatek, WynikNierozstrzygniety):
            # Zapis mógł dojść do KSeF: jak w kreatorze faktury przycisk stoi dla tej faktury, a komunikat mówi,
            # że nie wiadomo, czy korekta w KSeF jest.
            if numer is not None:
                self._numery_z_zastrzezeniem.add(numer)
            self._komunikat.setText(
                "NIE WIADOMO, czy serwer przyjął korektę. Nie wysyłaj jej ponownie, dopóki nie sprawdzisz tego "
                "w liście faktur sprzedaży."
            )
        self._przycisk_koryguj.setEnabled(self._przycisk_wolny())
        pokaz_blad_domenowy(self, wyjatek)

    def _przycisk_wolny(self) -> bool:
        """Czy „Wystaw korektę” można włączyć. W trakcie wysyłki nie, a po zapisie z zastrzeżeniem wraca dopiero,
        gdy numer wskazuje inną fakturę. Ponowna korekta tej samej dawałaby duplikat."""
        if self._numer_w_locie is not None:
            return False
        return self._numer.text().strip() not in self._numery_z_zastrzezeniem

    def _numer_zmieniony(self, _tekst: str) -> None:
        self._przycisk_koryguj.setEnabled(self._przycisk_wolny())
