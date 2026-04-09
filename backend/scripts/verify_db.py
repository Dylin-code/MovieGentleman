from sqlmodel import Session, select, func
from backend.database import engine
from backend.models import Movie, Tag

def verify():
    with Session(engine) as session:
        movie_count = session.exec(select(func.count(Movie.id))).one()
        tag_count = session.exec(select(func.count(Tag.id))).one()
        
        print(f"Total Movies: {movie_count}")
        print(f"Total Tags: {tag_count}")
        
        # Check one movie
        if movie_count > 0:
            movie = session.exec(select(Movie).limit(1)).first()
            print(f"Sample Movie: {movie.designation} - {movie.filename}")
            if movie.tags:
                print(f"  Tags: {[t.name for t in movie.tags]}")

if __name__ == "__main__":
    verify()
