# Price comparison

Give a product link or a name, and get the price of the same product in other Indian shops, lowest price first.
It also collects ratings, customer reviews, articles and YouTube videos. Use it as a small website or in the terminal.

## Start

You need Python (made with 3.14).

```
pip install -r requirements.txt
python -m playwright install chromium
python manage.py runserver
```

Then open http://127.0.0.1:8000

Or in the terminal (1 = prices, 2 = reviews and ratings, 3 = both):

```
python price_compare.py "iphone 18 pro" low 3
```

| Level | What it uses |
|---|---|
| low | free search engines, no API key needed |
| medium | + a browser and Serper |
| high | + more websites and Amazon prices |
| ultra | + all APIs at the same time |

## API keys (optional)

Copy `.env.local.example`, name the copy `.env.local`, and paste your keys. An API without a key stays off.
Git ignores `.env.local`, so your keys stay on your computer.

## Test

```
python test_price_compare.py
```

## Credits

- Animated icons by [Lordicon.com](https://lordicon.com) are not covered by this project's license.
- The heading is Tech Text from [React Bits](https://reactbits.dev/text-animations/tech-text). Its license is at the top of `comparison/static/comparison/tech-text.js`.
