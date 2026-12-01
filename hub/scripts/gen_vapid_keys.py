"""Print a new VAPID key pair as the two lines ``/etc/v4ult-hub.env`` needs.

The second line is a secret: send the output into the file (see the README), not the screen.
Making a new pair ends every existing subscription: the phone has to subscribe again.
"""

from v4ult_hub.push import generate_keys

if __name__ == "__main__":
    public, private = generate_keys()
    print(f"V4ULT_HUB_VAPID_PUBLIC_KEY={public}")
    print(f"V4ULT_HUB_VAPID_PRIVATE_KEY={private}")
