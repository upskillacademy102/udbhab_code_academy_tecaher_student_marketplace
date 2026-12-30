
"""
Supabase Storage backend for teacher profile photos.

Uploads images directly from Django to the configured Supabase
Storage bucket. Images are never permanently saved in MEDIA_ROOT.
"""

import mimetypes
import posixpath
import json
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import (
    ImproperlyConfigured,
    SuspiciousFileOperation,
)
from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.utils.deconstruct import deconstructible


@deconstructible
class SupabaseTeacherPhotoStorage(Storage):
    """
    Remote storage backend for teacher profile photographs.

    Uses the Supabase Storage REST API and a backend-only secret key.
    """

    allow_overwrite = True
    timeout = 30

    @property
    def base_url(self):
        value = getattr(settings, "SUPABASE_URL", "").rstrip("/")
        if not value:
            raise ImproperlyConfigured("SUPABASE_URL is not configured.")
        return value

    @property
    def bucket(self):
        value = getattr(settings, "SUPABASE_TEACHER_PHOTO_BUCKET", "")
        if not value:
            raise ImproperlyConfigured(
                "SUPABASE_TEACHER_PHOTO_BUCKET is not configured."
            )
        return value

    @property
    def secret_key(self):
        value = getattr(settings, "SUPABASE_SECRET_KEY", "")
        if not value:
            raise ImproperlyConfigured("SUPABASE_SECRET_KEY is not configured.")
        return value

    def _object_url(self, name, public=False):
        """
        Construct a Supabase object URL using normalized paths.
        """

        name = name.replace("\\", "/")
        name = posixpath.normpath(name)

        endpoint = "/storage/v1/object"

        if public:
            endpoint += "/public"

        return (
            f"{self.base_url}{endpoint}/"
            f"{quote(self.bucket, safe='')}/"
            f"{quote(name, safe='/')}"
        )
        
    def _request(self, request, allow_not_found=False):
        """
        Execute an HTTP request against Supabase Storage.

        New Supabase secret API keys are sent through the apikey
        header, not as JWT bearer tokens.
        """

        request.add_header("apikey", self.secret_key)

        try:
            with urlopen(request, timeout=self.timeout) as response:
                return response.read(), response.headers

        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")

            if allow_not_found and exc.code == 404:
                return None, None

            raise OSError(
                f"Supabase Storage returned HTTP {exc.code}: {detail[:300]}"
            ) from exc

        except URLError as exc:
            raise OSError(
                "Could not connect to Supabase Storage."
            ) from exc

    def get_available_name(self, name, max_length=None):
        """
        Generate a unique Supabase-compatible filename.

        Windows uses backslashes in paths, whereas Supabase
        requires forward slashes.
        """

        # Convert Windows path separators into URL-compatible separators.
        name = name.replace("\\", "/")

        # Normalize the path.
        name = posixpath.normpath(name)

        if (
            name in ("", ".", "..")
            or name.startswith("/")
            or name.startswith("../")
        ):
            raise SuspiciousFileOperation(
                "Invalid profile photo storage path."
            )

        directory, filename = posixpath.split(name)
        stem, extension = posixpath.splitext(filename)

        suffix = f"_{uuid4().hex}{extension.lower()}"

        directory_length = len(directory) + 1 if directory else 0

        if max_length is not None:
            available_length = (
                max_length - directory_length - len(suffix)
            )

            if available_length < 1:
                raise SuspiciousFileOperation(
                    "Profile photo filename exceeds maximum length."
                )

            stem = stem[:available_length]

        unique_filename = f"{stem}{suffix}"

        if directory:
            return posixpath.join(directory, unique_filename)

        return unique_filename

            
    def _save(self, name, content):
        """
        Upload the received image directly to Supabase.
        """

        if hasattr(content, "chunks"):
            file_data = b"".join(content.chunks())
        else:
            if hasattr(content, "seek"):
                content.seek(0)

            file_data = content.read()

        content_type = (
            getattr(content, "content_type", None)
            or mimetypes.guess_type(name)[0]
            or "application/octet-stream"
        )

        request = Request(
            self._object_url(name),
            data=file_data,
            headers={
                "Content-Type": content_type,
                "Cache-Control": "public, max-age=31536000, immutable",
                "x-upsert": "false",
            },
            method="POST",
        )

        self._request(request)

        return name

    def _open(self, name, mode="rb"):
        """
        Retrieve an existing image from Supabase.
        """

        if mode not in ("rb", "r"):
            raise ValueError("Supabase photo storage supports read-only access.")

        request = Request(
            self._object_url(name),
            method="GET",
        )

        data, _ = self._request(request)

        return ContentFile(data, name=name)

    def exists(self, name):
        """
        Check whether an object exists in the configured bucket.
        """

        request = Request(
            self._object_url(name),
            method="HEAD",
        )

        data, _ = self._request(request, allow_not_found=True)

        return data is not None

    def delete(self, name):
        """
        Delete an old teacher profile photo from Supabase.
        """

        endpoint = (
            f"{self.base_url}/storage/v1/object/"
            f"{quote(self.bucket, safe='')}"
        )

        payload = json.dumps({"prefixes": [name]}).encode("utf-8")

        request = Request(
            endpoint,
            data=payload,
            headers={
                "Content-Type": "application/json",
            },
            method="DELETE",
        )

        self._request(request)

    def size(self, name):
        """
        Return the stored image size in bytes.
        """

        request = Request(
            self._object_url(name),
            method="HEAD",
        )

        _, headers = self._request(request)

        return int(headers.get("Content-Length", 0))

    def url(self, name):
        """
        Return the public URL for the stored image.
        """

        return self._object_url(name, public=True)
