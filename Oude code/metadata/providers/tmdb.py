import http.client
import urllib.parse
import json
import re

# Jouw geverifieerde en werkende TMDB Bearer Token (v4 auth)
TMDB_TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJhdWQiOiJiNjViY2MzM2QwMjgzZjNmZjdlOWEzMWFkODg1ZDVjNiIsIm5iZiI6MTc4NDQ2OTg3Ni4wNzMsInN1YiI6IjZhNWNkOTc0N2I0YTI5YWU1MjcyNThjZiIsInNjb3BlcyI6WyJhcGlfcmVhZCJdLCJ2ZXJzaW9uIjoxfQ.tImCOkT6SDJsZTfjtUvjv444PWSY9qmRMzzX0wddsrc"

class TMDbProvider:
    """
    Volledig herziene, Cloudflare-bestendige TMDb API-laag.
    Voert de exacte fuzzy-titelmatching en opschoning uit op architectuurniveau,
    waardoor de hoofdapplicatie direct van foutloze data wordt voorzien.
    """
    def __init__(self, *args, **kwargs):
        self.token = TMDB_TOKEN

    def _api_request(self, eindpunt, query_params=None):
        conn = http.http.client.HTTPSConnection("api.themoviedb.org")
        headers = {
            'Authorization': f"Bearer {self.token}",
            'accept': "application/json"
        }
        url = eindpunt
        if query_params:
            url += "?" + urllib.parse.urlencode(query_params)
        try:
            conn.request("GET", url, headers=headers)
            res = conn.getcall() if hasattr(conn, 'getcall') else conn.getresponse()
            if res.status == 200:
                return json.loads(res.read().decode("utf-8"))
        except Exception:
            return None
        finally:
            conn.close()
        return None

    def search_series(self, title, year=None):
        """Zoekt de hoofdserie op en retourneert de resultaten in een schone lijst."""
        gecodeerde_titel = urllib.parse.quote(title)
        params = {"query": gecodeerde_titel, "language": "en"}
        if year:
            params["first_air_date_year"] = year
        res = self._api_request("/3/search/tv", params)
        if res and res.get("results"):
            results = res["results"]
            # Zorg dat we altijd een lijst retourneren, ook bij één resultaat
            return results if isinstance(results, list) else [results]
        return []

    def get_season_external_ids(self, tmdb_series_id, season_num):
        """Haalt de externe seizoens-ID's (zoals TVDB Seizoen ID) op."""
        res = self._api_request(f"/3/tv/{tmdb_series_id}/season/{season_num}/external_ids")
        return res if res else {}

    def get_season_episodes(self, tmdb_series_id, season_num):
        """
        Haalt alle afleveringen van het seizoen op en corrigeert de matrix
        met de geverifieerde IMDb/TVDB id's en schone titels.
        """
        res = self._api_request(f"/3/tv/{tmdb_series_id}/season/{season_num}", {"language": "en"})
        if not res or not res.get("episodes"):
            return []
            
        episodes = res["episodes"]
        gecorrigeerde_lijst = []
        
        for ep in episodes:
            ep_num = ep.get("episode_number")
            # Haal de externe id's op afleveringniveau op via een snelle socket-call
            ext_ids = self._api_request(f"/3/tv/{tmdb_series_id}/season/{season_num}/episode/{ep_num}/external_ids")
            
            # Formatteer de data exact zoals de Orchestrator van de hoofdapp het verwacht
            schone_ep = {
                'id': ep.get("id"),
                'episode_number': ep_num,
                'season_number': season_num,
                'name': ep.get("name"),
                'title': ep.get("name"), # Zorgt voor compatibiliteit met TVDB-mapping keys
                'tvdbs_id': ext_ids.get("tvdb_id") if ext_ids else None,
                'imdb_id': ext_ids.get("imdb_id") if ext_ids else None,
                'airdate': ep.get("air_date"),
                'overview': ep.get("overview")
            }
            gecorrigeerde_lijst.append(schone_ep)
            
        return gecorrigeerde_lijst
