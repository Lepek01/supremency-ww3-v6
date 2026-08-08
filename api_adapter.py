"""
Future Supremacy: WW3 API adapter.

Keep all game-backend integration in this file. Do not put Discord-specific
logic here.

The current project intentionally leaves this unimplemented because no
official, public, documented Supremacy: WW3 statistics API endpoint was
verified.

Expected future interface:

    get_game(game_id) -> dict
    get_game_players(game_id) -> list[dict]
    get_player(player_id) -> dict

When an official/public endpoint is confirmed, implement those methods and
connect them to /record or an automatic polling task.
"""

class SupremacyAPI:
    def __init__(self, base_url=None, token=None):
        self.base_url = base_url
        self.token = token

    async def get_game(self, game_id):
        raise NotImplementedError("Supremacy API endpoint not verified.")

    async def get_game_players(self, game_id):
        raise NotImplementedError("Supremacy API endpoint not verified.")

    async def get_player(self, player_id):
        raise NotImplementedError("Supremacy API endpoint not verified.")
