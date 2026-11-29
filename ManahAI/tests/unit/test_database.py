import pytest
from sqlalchemy import inspect

from src.core.database import build_engine, create_schema_for_tests


@pytest.mark.asyncio
async def test_foundation_schema_contains_only_encrypted_sensitive_fields() -> None:
    engine = build_engine("sqlite+aiosqlite:///:memory:")
    await create_schema_for_tests(engine)
    async with engine.connect() as connection:
        table_names = await connection.run_sync(
            lambda sync_connection: set(inspect(sync_connection).get_table_names())
        )
        columns = await connection.run_sync(
            lambda sync_connection: {
                column["name"]
                for column in inspect(sync_connection).get_columns("crisis_plans")
            }
        )
    await engine.dispose()

    assert {
        "caregivers",
        "care_recipients",
        "crisis_plans",
        "verified_helplines",
        "crisis_sessions",
        "inbound_events",
        "outbox",
    } <= table_names
    assert "encrypted_triggers" in columns
    assert "encrypted_emergency_contacts" in columns
    assert "triggers" not in columns
    assert "raw_transcript" not in table_names
