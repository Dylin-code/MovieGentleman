from __future__ import annotations

import json
import os
import sys

from sqlmodel import Session, select

from backend.database import create_db_and_tables, engine
from backend.models import Movie, Tag

DEFAULT_JSON_PATH = os.environ.get("MOVIEGENTLEMAN_SEED_JSON", "")


def resolve_json_path() -> str:
    if len(sys.argv) > 1:
        return sys.argv[1]
    return DEFAULT_JSON_PATH


def seed_data() -> None:
    json_path = resolve_json_path()
    if not json_path:
        print("Error: JSON path not provided.")
        print("Usage: python -m backend.scripts.seed_data <path-to-MovieSavePack.json>")
        print("Or set MOVIEGENTLEMAN_SEED_JSON.")
        return

    if not os.path.exists(json_path):
        print(f"Error: JSON file not found at {json_path}")
        return

    print("Creating database tables...")
    create_db_and_tables()

    print("Loading JSON data...")
    with open(json_path, "r", encoding="utf-8") as file:
        data = json.load(file)

    movies_data = data.get("Movies", [])
    print(f"Found {len(movies_data)} movies.")

    with Session(engine) as session:
        tag_cache: dict[str, Tag] = {}
        existing_tags = session.exec(select(Tag)).all()
        for tag in existing_tags:
            tag_cache[tag.name] = tag

        count = 0
        for movie_data in movies_data:
            existing_movie = session.exec(
                select(Movie).where(Movie.filename == movie_data["Name"])
            ).first()
            if existing_movie:
                continue

            movie = Movie(
                designation=movie_data.get("Designation", ""),
                filename=movie_data.get("Name", ""),
                path=movie_data.get("Path", ""),
                girl_name=movie_data.get("Girl"),
                feel=movie_data.get("Feel", 0),
            )

            for tag_data in movie_data.get("Tags", []):
                tag_name = tag_data.get("Display")
                if not tag_name:
                    continue

                if tag_name in tag_cache:
                    tag_obj = tag_cache[tag_name]
                else:
                    tag_obj = Tag(name=tag_name)
                    session.add(tag_obj)
                    session.commit()
                    session.refresh(tag_obj)
                    tag_cache[tag_name] = tag_obj

                movie.tags.append(tag_obj)

            session.add(movie)
            count += 1
            if count % 100 == 0:
                print(f"Processed {count} movies...")
                session.commit()

        session.commit()
        print(f"Done! Imported {count} new movies.")


if __name__ == "__main__":
    seed_data()
