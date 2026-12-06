"""Password hashing helpers and Cyrillic-aware slugs."""

from __future__ import annotations

from sqlsymphony_orm.security.hashing import HashAlgorithm, PlainHasher, SaltedHasher
from sqlsymphony_orm.utils.slugger import slugify


def main() -> None:
    plain = PlainHasher(HashAlgorithm.SHA256)
    digest = plain.hash("correct horse battery staple")
    print("plain hash verify:", plain.verify("correct horse battery staple", digest))
    print("plain hash rejects:", not plain.verify("wrong", digest))

    salted = SaltedHasher(HashAlgorithm.SHA256, salt="application-salt")
    salted_digest = salted.hash("password")
    print("salted verify:", salted.verify("password", salted_digest))
    print("salted hex:", salted.hash("password", hexdigest=True)[:16], "...")

    print("slug:", slugify("Привет, мир! SQLSymphony ORM"))
    print("unicode slug:", slugify("Привет, мир!", allow_unicode=True))


if __name__ == "__main__":
    main()
