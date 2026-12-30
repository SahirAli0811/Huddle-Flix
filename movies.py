import json
import os
import time
from difflib import SequenceMatcher
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from dotenv import load_dotenv

load_dotenv()
def get_json(url, headers={}):
    for attempt in range(10):
        try:
            with urlopen(Request(url, headers=headers), timeout=20) as response:
                return json.load(response)
        except HTTPError:
            raise
        except OSError as error:
            problem = error
            time.sleep(0.5)
    raise problem


def tmdb(path, **params):
    headers = {"Authorization": f"Bearer {os.environ['TMDB_TOKEN']}"}
    return get_json(f"https://api.themoviedb.org/3/{path}?{urlencode(params)}", headers)


def find_movie(name):
    results = tmdb("search/movie", query=name)["results"]
    if results:
        return tmdb(f"movie/{results[0]['id']}")

    def similarity(film):
        return SequenceMatcher(None, name.lower(), film["title"].lower()).ratio()

    for length in range(len(name) - 1, max(3, len(name) // 2), -1):
        results = tmdb("search/movie", query=name[:length])["results"]
        if results:
            best = max(results, key=similarity)
            if similarity(best) >= 0.75:
                return tmdb(f"movie/{best['id']}")
    return None


def find_video(movie):
    base = os.environ.get("SECRET_LINK", "").strip()
    if not base or not movie.get("id"):
        return None
    return f"{base.rstrip('/')}/{movie['id']}"


if __name__ == "__main__":
    movie = find_movie(input("Movie: "))
    if movie is None:
        print("TMDB doesn't know that movie")
    else:
        print(movie["id"], movie["title"], movie["release_date"])
        print(find_video(movie))
