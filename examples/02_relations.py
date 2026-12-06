"""Foreign keys, reverse managers and one-to-one relations."""

from __future__ import annotations

import tempfile
from pathlib import Path

from sqlsymphony_orm import (
    CharField,
    ForeignKey,
    IntegerField,
    Model,
    OneToOneField,
    TextField,
    configure,
)


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        engine = configure(f"sqlite:///{Path(directory) / 'relations.db'}")

        class Author(Model):
            name = CharField(max_length=80, null=False)
            bio = TextField(null=True)

        class Book(Model):
            title = CharField(max_length=120, null=False)
            year = IntegerField(default=2026)
            author = ForeignKey(Author, related_name="books", on_delete="CASCADE")

        class Profile(Model):
            author = OneToOneField(Author, related_name="profile", on_delete="CASCADE")
            website = CharField(max_length=200, null=True)

        engine.create_all(Author, Book, Profile)

        author = Author.objects.create(name="Ursula K. Le Guin", bio="Science fiction writer")
        author.books.create(title="The Left Hand of Darkness", year=1969)
        author.books.create(title="The Dispossessed", year=1974)
        Profile.objects.create(author=author, website="https://example.com/ursula")

        print("books:", [book.title for book in author.books.all()])
        print("book count:", author.books.count())
        print("profile website:", author.profile.website)

        first_book = Book.objects.filter(author=author).first()
        assert first_book is not None
        print("author of first book:", first_book.author.name)
        print("books filtered by author:", Book.objects.filter(author=author).count())

        engine.close()


if __name__ == "__main__":
    main()
