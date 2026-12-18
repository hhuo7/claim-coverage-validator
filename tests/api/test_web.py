import httpx


async def test_the_page_is_served_at_the_root(client: httpx.AsyncClient) -> None:
    response = await client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert 'id="validate"' in response.text
    assert 'data-kind="policy"' in response.text
    assert 'data-kind="claim"' in response.text


async def test_assets_are_served(client: httpx.AsyncClient) -> None:
    script = await client.get("/app.js")
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
    assert "innerHTML" not in script.text
    style = await client.get("/app.css")
    assert style.status_code == 200
    assert style.headers["content-type"].startswith("text/css")


async def test_api_routes_still_win_over_the_static_mount(client: httpx.AsyncClient) -> None:
    assert (await client.get("/health")).json() == {"status": "ok"}
    assert (await client.get("/docs")).status_code == 200
    assert (await client.get("/openapi.json")).json()["info"]["title"]


async def test_unknown_api_ids_still_return_problem_json(client: httpx.AsyncClient) -> None:
    response = await client.get("/claims/clm_00000000000000000000000000")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
