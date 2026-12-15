import os
import subprocess


KEY_FOLDER = os.path.join(
    os.path.dirname(__file__),
    "keys"
)


os.makedirs(
    KEY_FOLDER,
    exist_ok=True
)



def generate_key(name):

    safe_name = name.replace(
        " ",
        "_"
    )


    private_key = os.path.join(
        KEY_FOLDER,
        safe_name
    )


    public_key = private_key + ".pub"



    if not os.path.exists(private_key):

        subprocess.run(
            [
                "ssh-keygen",
                "-t",
                "ed25519",
                "-f",
                private_key,
                "-N",
                ""
            ],
            check=True
        )



    return {

        "private": private_key,

        "public": public_key

    }





def read_public_key(path):

    with open(
        path,
        "r"
    ) as f:

        return f.read()