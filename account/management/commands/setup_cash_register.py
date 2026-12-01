from getpass import getpass
import sys

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction

from account.models import CustomUser


class Command(BaseCommand):
    help = "Create the single shared Caisse account."

    def add_arguments(self, parser):
        parser.add_argument("email")
        parser.add_argument("--password-stdin", action="store_true")

    def handle(self, email, password_stdin, **options):
        email = email.strip().lower()
        password = sys.stdin.readline().rstrip("\r\n") if password_stdin else getpass("Caisse password: ")
        user = CustomUser(email=email, first_name="Caisse", is_cash_register=True, can_print=True)
        try:
            validate_email(email)
            validate_password(password, user)
            with transaction.atomic():
                existing = CustomUser.objects.filter(is_cash_register=True).first()
                if existing:
                    if existing.email == email and existing.is_active and existing.check_password(password):
                        self.stdout.write("Caisse account already configured.")
                        return
                    raise CommandError("A shared Caisse account already exists.")
                user.set_password(password)
                user.save()
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages)) from None
        except IntegrityError:
            raise CommandError("The email is already in use or a shared account already exists.") from None
        self.stdout.write(self.style.SUCCESS("Shared Caisse account configured."))
