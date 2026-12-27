def test_typed_guest_is_added_to_players_when_session_starts(api_client, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "AUTH_DISABLED", True)

    club = api_client.post("/api/clubs", json={"name": "Guest Player Test"}).json()
    table_response = api_client.post(
        f"/api/clubs/{club['id']}/tables",
        json={"name": "Table 1", "billingMode": "hourly", "hourlyRate": 240},
    )
    assert table_response.status_code == 201, table_response.text

    existing_response = api_client.post(
        f"/api/clubs/{club['id']}/members",
        json={"name": "Known Player"},
    )
    assert existing_response.status_code == 201, existing_response.text
    existing = existing_response.json()

    session_response = api_client.post(
        f"/api/clubs/{club['id']}/sessions",
        json={
            "tableId": table_response.json()["id"],
            "players": [
                {"label": "Known Player", "type": "guest", "addToPlayers": True},
                {"label": "New Guest", "type": "guest", "addToPlayers": True},
            ],
        },
    )

    assert session_response.status_code == 201, session_response.text
    players = session_response.json()["players"]
    assert players[0]["type"] == "member"
    assert players[0]["memberId"] == existing["id"]
    assert players[1]["type"] == "member"
    assert players[1]["label"] == "New Guest"
    assert players[1]["memberId"]

    members = api_client.get(f"/api/clubs/{club['id']}/members").json()
    assert sum(member["name"] == "Known Player" for member in members) == 1
    assert sum(member["name"] == "New Guest" for member in members) == 1
