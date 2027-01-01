# Price comparison

Give a product link, a name, a photo or your voice, and get the price of the same product in other shops, lowest price first.
Shops of India, the USA, the UK and the UAE, in their own money.
It also collects ratings, customer reviews, articles and YouTube videos. Use it as a small website or in the terminal.

## Start

You need Python (made with 3.14).

```
pip install -r requirements.txt
python -m playwright install chromium
python manage.py runserver
```

Then open http://127.0.0.1:8000

Voice search needs a speech model (one time, 486 MB). Without it, your browser's own speech service is used:

```
python -c "from faster_whisper import download_model; download_model('small')"
```

For real voices in Hindi, Arabic and other languages, also install the better model (one time, 1.5 GB):

```
python -c "from faster_whisper import download_model; download_model('medium')"
```

Or in the terminal (1 = prices, 2 = reviews and ratings, 3 = both):

```
python price_compare.py "iphone 18 pro" low 3
python price_compare.py "iphone 18 pro" medium 3 US
```

## Four ways to search

| Way | What happens |
|---|---|
| Link | finds the same product in other shops |
| Text | a name, or a sentence: `best phone under 20000`, `cheapest iphone 16 in dubai`, `reviews of sony wh-1000xm5`, `s24 vs iphone 15`. Also Hinglish, Hindi and Arabic: `20 हजार के अंदर अच्छा फोन` |
| Image | a photo suggests products, you choose one. Low: barcode and text on the box. Medium: + Wikipedia and Wikidata. High: + pictures that look like yours (CLIP, install once: `python -m comparison.looks`, about 155 MB) and Gemini, a vision model (`GEMINI_API_KEY`, free calls every day; on the free tier Google may use the photos to improve its products). Ultra: + Google Lens (SerpApi, 1 credit) |
| Voice | speak English, Hindi, Hinglish, Arabic or another language. The words appear in English in the box, you correct them and press Enter |

| Level | What it uses |
|---|---|
| low | free search engines, no API key needed. The browser opens up to 3 shops, Amazon first |
| medium | + a browser and Serper |
| high | + more websites and Amazon prices |
| ultra | + all APIs at the same time |

## API keys (optional)

Copy `.env.local.example`, name the copy `.env.local`, and paste your keys. An API without a key stays off.
Git ignores `.env.local`, so your keys stay on your computer.

On the page "API keys" (only on your own computer) you see all calls and credits, and you can add, replace, test and remove keys.
More than one key for an API: `SERPAPI_API_KEY`, `SERPAPI_API_KEY_2`, `SERPAPI_API_KEY_3` ... When a key has no credits left, the next one is used.
Serper, Brave and SearchApi limit this in their terms, so there the next API is used instead. Use only keys you are allowed to have.

## Price history

Every search saves the prices that it found, with the date, in `price_history.db`. One price for each shop page and day.
So the history starts with your first search. To fill it every day without searching, read the saved pages again (uses no API):

    python manage.py update_prices

Or start the server with `UPDATE_PRICES=1`, then it does this every morning. It reads only products that somebody searched in the
last 30 days. A shop that refuses us gets no new price that day.

Prices from before your first search are not free anywhere for all Indian shops. Keepa sells them (paid, only Amazon).

## API for another website

| Address | What it does |
|---|---|
| `POST /api/searches/` | Start a search: `{"product": "sony wh-1000xm5", "level": "low", "choice": "1", "country": "IN"}`. Gives an `id`. The same search again within 10 minutes gives the same `id`, so it is ready at once |
| `GET /api/searches/<id>/` | `status` is `running`, `done` or `failed`. When it is done: `result` |
| `GET /api/health/` | `{"ok": true}`, needs no token |

Send the header `Authorization: Bearer <API_TOKEN>`. New in `result`:

- `image`: a link to the product photo, or `""`. Each shop in `rows` has its own `image` too.
- `price_history`: `null` if there is no sure price. Else `points` (the lowest price of every day), `lowest`, `highest`, `average`,
  `days`, `since`, `currency`, and `shops` with the points of each shop. A point is `{"date": "2026-12-30", "price": 22999, "text": "₹22,999", "shop": "croma.com"}`.
  With `days` = 1 there is only today's price, so it is not a line yet.

- `unread`: shops without a price. `refused` = `true`: the shop does not allow programs to read its page.

**Send `X-Visitor` too:** the address or any id of the visitor on your website. Then one visitor (or bot) can do only 10 searches, 10 photos,
20 recordings and 20 suggestions in an hour. More gives the error 429 with a text that you can show. Without this header there is no limit per visitor.

One word like `shoes` gives the error 422 with a text that you can show.

## Put the API online

The `Dockerfile` has everything. The server needs about 2 GB of memory and a disk for `/data` (else the price history is lost at
every restart). Set there: `API_TOKEN` (a long secret), `ALLOWED_HOSTS` (the name of the server, like `api.example.com`) and your API
keys from `.env.local`. Never copy the file `.env.local` itself. Only the API is online then, the page and the developer page stay off.

## Limits and blocked shops

- `comparison/limits.py`: how much one visitor may do in an hour. You on your own computer have no limit.
- Every API is called at most 50 times a day, for all visitors together. Change it with `DAILY_API_CALLS` in `.env.local`, then restart.
- `comparison/blocked.py`: a shop that refuses us in 2 searches is left alone for 3 days. Its price can still come from an API.

## Good manners

`comparison/polite.py` has the rules for every shop page and article that we open, so shops have less reason to block us:

- One page at a time from each shop, with a pause of 1 second (or longer, if the shop asks for it in robots.txt).
- A shop says "too many requests" (429): we wait as long as it asks. Longer than 10 seconds = no more visits until that time is over.
- A page that we read in the last 3 hours is not read again (`page_cache.db`). `PAGE_HOURS = 0` turns this off.
- Pages that robots.txt closes to programs are not opened.

## Test

```
python test_price_compare.py
python test_location.py
python test_keys.py
python test_intent.py
python test_image.py
python test_voice.py
python test_languages.py
python -m unittest test_api test_developer test_assistant test_history test_limits test_polite
```

## Credits

- Animated icons by [Lordicon.com](https://lordicon.com) are not covered by this project's license.
- The heading is Tech Text from [React Bits](https://reactbits.dev/text-animations/tech-text). Its license is at the top of `comparison/static/comparison/tech-text.js`.
