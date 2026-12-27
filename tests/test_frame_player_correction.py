def test_winner_correction_can_replace_a_frame_player_with_a_member(api_client, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "AUTH_DISABLED", True)

    club = api_client.post("/api/clubs", json={"name": "Frame Player Correction"}).json()
    table_response = api_client.post(
        f"/api/clubs/{club['id']}/tables",
        json={"name": "Table 1", "billingMode": "hourly", "hourlyRate": 60, "minCharge": 30},
    )
    assert table_response.status_code == 201, table_response.text

    member_response = api_client.post(
        f"/api/clubs/{club['id']}/members",
        json={"name": "Arjun"},
    )
    assert member_response.status_code == 201, member_response.text
    member = member_response.json()
    old_member_response = api_client.post(
        f"/api/clubs/{club['id']}/members",
        json={"name": "Old Payer"},
    )
    assert old_member_response.status_code == 201, old_member_response.text
    old_member = old_member_response.json()

    session_response = api_client.post(
        f"/api/clubs/{club['id']}/sessions",
        json={
            "tableId": table_response.json()["id"],
            "players": [
                {"label": "Guest Winner", "type": "guest"},
                {"label": "Old Payer", "type": "member", "memberId": old_member["id"]},
            ],
        },
    )
    assert session_response.status_code == 201, session_response.text
    session = session_response.json()
    players = session["players"]
    stopped = api_client.post(f"/api/clubs/{club['id']}/sessions/{session['id']}/stop")
    assert stopped.status_code == 200, stopped.text

    frame_response = api_client.post(
        f"/api/clubs/{club['id']}/sessions/{session['id']}/confirm",
        json={"winners": [players[0]["pid"]], "cashPaid": 0},
        headers={"x-client": "web"},
    )
    assert frame_response.status_code == 200, frame_response.text
    frame = frame_response.json()

    correction = api_client.patch(
        f"/api/clubs/{club['id']}/frames/{frame['id']}/winners",
        json={
            "winnerPlayerIds": [players[0]["pid"]],
            "players": [
                {"pid": players[0]["pid"], "label": "Guest Winner"},
                {"pid": players[1]["pid"], "label": "Arjun", "memberId": member["id"]},
            ],
        },
    )

    assert correction.status_code == 200, correction.text
    corrected_frame = correction.json()["frame"]
    corrected_player = next(player for player in corrected_frame["players"] if player["pid"] == players[1]["pid"])
    assert corrected_player["label"] == "Arjun"
    assert corrected_player["type"] == "member"
    assert corrected_player["memberId"] == member["id"]
    assert any(line.get("memberId") == member["id"] for line in corrected_frame["settlements"])
    members_now = api_client.get(f"/api/clubs/{club['id']}/members").json()
    updated_target = next(row for row in members_now if row["id"] == member["id"])
    updated_old_member = next(row for row in members_now if row["id"] == old_member["id"])
    assert updated_target["dueAmount"] > 0
    assert updated_old_member["dueAmount"] == 0
