def test_live_session_player_can_be_renamed(api_client, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "AUTH_DISABLED", True)

    club = api_client.post("/api/clubs", json={"name": "Rename Test"}).json()
    table_response = api_client.post(
        f"/api/clubs/{club['id']}/tables",
        json={"name": "Table 1", "billingMode": "hourly", "hourlyRate": 240, "glovePrice": 30},
    )
    assert table_response.status_code == 201, table_response.text
    table = table_response.json()

    session_response = api_client.post(
        f"/api/clubs/{club['id']}/sessions",
        json={
            "tableId": table["id"],
            "players": [{"label": "Guest 3", "type": "guest"}],
            "gloveSeatIndexes": [0],
        },
    )
    assert session_response.status_code == 201
    session = session_response.json()
    player = session["players"][0]

    renamed = api_client.patch(
        f"/api/clubs/{club['id']}/sessions/{session['id']}",
        json={
            "notes": "",
            "players": [{"pid": player["pid"], "label": "Rahul", "type": "guest"}],
        },
    )

    assert renamed.status_code == 200
    assert renamed.json()["players"][0]["label"] == "Rahul"
    assert renamed.json()["players"][0]["type"] == "guest"
    assert renamed.json()["gloves"][0]["label"] == "Rahul"

    member_response = api_client.post(
        f"/api/clubs/{club['id']}/members",
        json={"name": "Arjun"},
    )
    assert member_response.status_code == 201, member_response.text
    member = member_response.json()

    changed = api_client.patch(
        f"/api/clubs/{club['id']}/sessions/{session['id']}",
        json={
            "notes": "",
            "players": [{
                "pid": player["pid"],
                "label": member["name"],
                "type": "member",
                "memberId": member["id"],
            }],
        },
    )

    assert changed.status_code == 200
    assert changed.json()["players"][0]["label"] == "Arjun"
    assert changed.json()["players"][0]["type"] == "member"
    assert changed.json()["players"][0]["memberId"] == member["id"]
    assert changed.json()["gloves"][0]["label"] == "Arjun"
