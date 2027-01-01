"""
What does the photo look like? Level high and higher. Free: it runs on this computer, and the picture search needs no key.

    1. CLIP (an AI model) says which kind of product it is: "headphones"
    2. Bing or DuckDuckGo searches pictures of the text on the photo. Without text we only tell the kind, because
       CLIP cannot see the difference between two Nike shoes
    3. The pictures that look most like your photo give the names. ImageHash finds the very same picture, CLIP finds similar ones

We send only words, never your photo.
Install the model once:   python -m comparison.looks        (about 155 MB)
"""

import io
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import numpy as np
import requests
from PIL import Image

import price_compare as pc
from comparison import countries

MODEL = "Xenova/clip-vit-base-patch32"
FILES = ("onnx/vision_model_quantized.onnx", "onnx/text_model_quantized.onnx", "tokenizer.json")
KINDS = ("smartphone", "laptop", "tablet computer", "smartwatch", "wrist watch", "headphones", "wireless earbuds", "bluetooth speaker", "television",
         "camera", "computer mouse", "keyboard", "monitor", "printer", "power bank", "charger", "game controller", "refrigerator", "washing machine",
         "microwave oven", "air conditioner", "air purifier", "ceiling fan", "mixer grinder", "electric kettle", "iron", "vacuum cleaner", "hair dryer",
         "trimmer", "running shoes", "sneakers", "sandals", "high heels", "t-shirt", "shirt", "jeans", "dress", "saree", "kurta", "jacket", "handbag",
         "backpack", "suitcase", "sunglasses", "ring", "necklace", "lipstick", "perfume bottle", "face cream", "shampoo bottle", "toothbrush",
         "water bottle", "cooking pan", "chair", "sofa", "table lamp", "mattress", "toy", "book", "bicycle", "football", "cricket bat", "guitar")
SURE = 0.50             # how sure CLIP must be about the kind. In our test it was then right 17 of 21 times. Brands: not good enough
SIMILAR = 0.75          # 1 = the same picture
SAME_PICTURE = 6        # ImageHash: how many of the 64 points may be different
MOST_PICTURES = 20
lock, models = threading.Lock(), {}


def find_files():
    """Where the model is on this computer, or [] if it is not installed."""
    try:
        from huggingface_hub import try_to_load_from_cache
        files = [try_to_load_from_cache(MODEL, name) for name in FILES]
    except Exception:
        return []
    return files if all(isinstance(file, str) for file in files) else []


def load():
    """Load the model once. It is slow, so only when needed."""
    with lock:
        if not models:
            import onnxruntime
            from tokenizers import Tokenizer
            vision, text, tokenizer = find_files()
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = 4
            tokens = Tokenizer.from_file(tokenizer)
            tokens.enable_padding()
            models.update(vision=onnxruntime.InferenceSession(vision, options, providers=["CPUExecutionProvider"]),
                          text=onnxruntime.InferenceSession(text, options, providers=["CPUExecutionProvider"]), tokens=tokens)
            models["kinds"] = describe_words([f"a photo of a {kind}" for kind in KINDS])
    return models


def same_length(vectors):
    return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)


def describe_words(sentences):
    ids = np.array([line.ids for line in models["tokens"].encode_batch(sentences)], dtype=np.int64)
    return same_length(models["text"].run(["text_embeds"], {"input_ids": ids})[0])


def describe_pictures(images):
    """512 numbers for each picture. Pictures that look the same get nearly the same numbers."""
    square = []
    for image in images:
        small = image.convert("RGB")
        small.thumbnail((224, 224))
        page = Image.new("RGB", (224, 224), "white")
        page.paste(small, ((224 - small.width) // 2, (224 - small.height) // 2))
        square.append((np.asarray(page, dtype=np.float32) / 255 - (0.4815, 0.4578, 0.4082)) / (0.2686, 0.2613, 0.2758))
    pixels = np.stack(square).transpose(0, 3, 1, 2).astype(np.float32)
    return same_length(load()["vision"].run(["image_embeds"], {"pixel_values": pixels})[0])


def find_kind(vector):
    """'headphones', or '' if CLIP is not sure."""
    points = np.exp(100 * load()["kinds"] @ vector)
    chances = points / points.sum()
    return KINDS[int(chances.argmax())] if chances.max() >= SURE else ""


def search_pictures(words, country):
    """[{"title": ..., "url": the page, "thumbnail": ...}] from the first picture search that answers"""
    for engine in ("bing", "duckduckgo"):
        try:
            found = pc.DDGS(timeout=8).images(words, region=countries.get(country).region, backend=engine, max_results=MOST_PICTURES)
        except Exception:               # nothing found, or too many questions
            continue
        if found:
            return found[:MOST_PICTURES]
    return []


def download_picture(result):
    """The small picture. Bing keeps all of them, so we never open an unknown website here."""
    address = result.get("thumbnail") or ""
    if not (urlparse(address).hostname or "").endswith(".bing.net"):
        return None
    try:
        reply = requests.get(address, timeout=(4, 6), hooks=pc.ONLY_PUBLIC)
        return Image.open(io.BytesIO(reply.content)).convert("RGB")
    except Exception:
        return None


def likeness(image, vector, pictures):
    """How much each picture looks like yours: 1 = the same picture"""
    import imagehash
    mine = imagehash.phash(image)
    scores = describe_pictures(pictures) @ vector
    return [1.0 if mine - imagehash.phash(picture) <= SAME_PICTURE else float(score) for picture, score in zip(pictures, scores)]


def find(image, text="", country="IN", log=print):
    """A photo -> ("headphones" or "", [{"title", "link", "thumbnail", "score"}]), the most similar first."""
    kind = ""
    if not find_files():
        log("[Looks] The CLIP model is not installed. See comparison/looks.py")
        return "", []
    try:
        vector = describe_pictures([image])[0]
        kind = find_kind(vector)
        found = search_pictures(text, country) if text else []
        with ThreadPoolExecutor(max_workers=10) as pool:
            ready = [(result, picture) for result, picture in zip(found, pool.map(download_picture, found)) if picture]
        scores = likeness(image, vector, [picture for result, picture in ready]) if ready else []
    except Exception as error:          # a bonus must never stop the search
        log(f"[Looks] Stopped: {type(error).__name__}")
        return kind, []
    matches = [{"title": result["title"], "link": result["url"], "thumbnail": result["thumbnail"], "score": score}
               for (result, picture), score in zip(ready, scores) if score >= SIMILAR]
    log(f"[Looks] Searched pictures of: {text or 'nothing'}. {len(matches)} of {len(ready)} look like your photo.")
    return kind, sorted(matches, key=lambda match: -match["score"])


if __name__ == "__main__":
    from huggingface_hub import hf_hub_download
    print("Installed:", *[hf_hub_download(MODEL, name) for name in FILES], sep="\n")
