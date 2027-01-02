"""Podstawy prawne modułu bank: oznaczenie płatności numerem KSeF (art. 108g ustawy o VAT)."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

PODSTAWA_108G_1 = Podstawa(
    "DU/2004/535",
    "art. 108g ust. 1",
    "Obowiązek ten dotyczy również podatnika innego niż nabywca towaru lub usługi, dokonującego płatności za faktury wystawione na rzecz tego nabywcy.",
)
PODSTAWA_108G_2 = Podstawa(
    "DU/2004/535",
    "art. 108g ust. 2",
    "W przypadku gdy płatność jest dokonywana przy użyciu polecenia zapłaty, o którym mowa w art. 3 ust. 2 ustawy z dnia 19 sierpnia 2011 r. o usługach płatniczych, obowiązek, o którym mowa w ust. 1, dotyczy wystawcy faktury.",
)
PODSTAWA_108G_3 = Podstawa(
    "DU/2004/535",
    "art. 108g ust. 3",
    "Status podatnika, o którym mowa w ust. 1, na rzecz którego dokonywana jest płatność, dotyczący jego zarejestrowania jako podatnika VAT czynnego jest ustalany na podstawie wykazu, o którym mowa w art. 96b ust. 1, na dzień dokonywania płatności za faktury, o których mowa w ust. 1.",
)