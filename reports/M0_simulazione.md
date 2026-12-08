# Simulazione del carico (20 ore a settimana)

È un calcolo, non una misura delle quote.
Foto: 20 per giorno di lezione (caso pesante), 2000+1000 token (ipotesi).
Scrittura: 27800+13000 token per ora (ipotesi). Per Gemma si usano gli stessi volumi.
Limiti: Cloudflare 10.000 neuroni al giorno; Groq 8 ore di audio e 200.000 token al giorno per modello. Il rinnovo giornaliero senza riporto è un'ipotesi. La revisione è esclusa (usa solo quota avanzata).

## A. Groq disponibile (PC o rete senza blocco)

| Sett. | Giorno | Ore | Audio Groq | Token scrittura Groq | Neuroni Cloudflare | Arretrato audio (h) | Arretrato appunti (h) | Foto in coda |
|---|---|---|---|---|---|---|---|---|
| 1 | Lunedì | 2 | 26% | 81600 | 909 | 0.0 | 0.0 | 0 |
| 1 | Martedì | 6 | 79% | 180000 | 1874 | 0.0 | 0.0 | 0 |
| 1 | Mercoledì | 5 | 66% | 180000 | 1266 | 0.0 | 0.0 | 0 |
| 1 | Giovedì | 3 | 39% | 122400 | 909 | 0.0 | 0.0 | 0 |
| 1 | Venerdì | 4 | 52% | 163200 | 909 | 0.0 | 0.0 | 0 |
| 1 | Sabato | 0 | 0% | 0 | 0 | 0.0 | 0.0 | 0 |
| 1 | Domenica | 0 | 0% | 0 | 0 | 0.0 | 0.0 | 0 |
| 2 | Lunedì | 2 | 26% | 81600 | 909 | 0.0 | 0.0 | 0 |
| 2 | Martedì | 6 | 79% | 180000 | 1874 | 0.0 | 0.0 | 0 |
| 2 | Mercoledì | 5 | 66% | 180000 | 1266 | 0.0 | 0.0 | 0 |
| 2 | Giovedì | 3 | 39% | 122400 | 909 | 0.0 | 0.0 | 0 |
| 2 | Venerdì | 4 | 52% | 163200 | 909 | 0.0 | 0.0 | 0 |
| 2 | Sabato | 0 | 0% | 0 | 0 | 0.0 | 0.0 | 0 |
| 2 | Domenica | 0 | 0% | 0 | 0 | 0.0 | 0.0 | 0 |

## B. Questo PC: Groq bloccato, solo Cloudflare

| Sett. | Giorno | Ore | Audio Groq | Token scrittura Groq | Neuroni Cloudflare | Arretrato audio (h) | Arretrato appunti (h) | Foto in coda |
|---|---|---|---|---|---|---|---|---|
| 1 | Lunedì | 2 | — | — | 7999 | 0.0 | 0.0 | 0 |
| 1 | Martedì | 6 | — | — | 10000 | 2.6 | 6.0 | 20 |
| 1 | Mercoledì | 5 | — | — | 10000 | 4.2 | 11.0 | 40 |
| 1 | Giovedì | 3 | — | — | 10000 | 3.8 | 14.0 | 60 |
| 1 | Venerdì | 4 | — | — | 10000 | 4.4 | 18.0 | 80 |
| 1 | Sabato | 0 | — | — | 10000 | 1.0 | 18.0 | 80 |
| 1 | Domenica | 0 | — | — | 10000 | 0.0 | 6.3 | 80 |
| 2 | Lunedì | 2 | — | — | 10000 | 0.0 | 1.5 | 100 |
| 2 | Martedì | 6 | — | — | 10000 | 2.6 | 7.5 | 120 |
| 2 | Mercoledì | 5 | — | — | 10000 | 4.2 | 12.5 | 140 |
| 2 | Giovedì | 3 | — | — | 10000 | 3.8 | 15.5 | 160 |
| 2 | Venerdì | 4 | — | — | 10000 | 4.4 | 19.5 | 180 |
| 2 | Sabato | 0 | — | — | 10000 | 1.0 | 19.5 | 180 |
| 2 | Domenica | 0 | — | — | 10000 | 0.0 | 7.8 | 180 |

Senza Groq servono circa **75.445 neuroni a settimana** contro 70.000 gratuiti (108%).
