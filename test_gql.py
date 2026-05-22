import httpx

def get_live_streamer_with_drops(game_name: str) -> str | None:
    url = "https://gql.twitch.tv/gql"
    headers = {
        "Client-Id": "kimne78kx3ncx6brgo4mv6wki5h1ko"
    }
    payload = [
        {
            "operationName": "DirectoryPage_Game",
            "variables": {
                "name": game_name.lower(),
                "options": {
                    "sort": "VIEWER_COUNT",
                    "tags": ["c2542d6d-cd14-4667-8b24-136c301cf268"]
                }
            },
            "query": """
            query DirectoryPage_Game($name: String!, $options: ConnectionOptions) {
                game(name: $name) {
                    id
                    name
                    streams(options: $options) {
                        edges {
                            node {
                                broadcaster {
                                    login
                                    displayName
                                }
                            }
                        }
                    }
                }
            }
            """
        }
    ]
    
    res = httpx.post(url, json=payload, headers=headers, timeout=12.0)
    print("Status:", res.status_code)
    print("Raw Response:", res.json())

get_live_streamer_with_drops("Valorant")
