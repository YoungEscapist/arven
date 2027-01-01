# Verify Arven Linux 0.1.0-alpha.1

[A New Chapter](https://github.com/YoungEscapist/arven/releases/tag/v0.1.0-alpha.1) has a signed Git tag and a separate OpenSSH signature over `SHA256SUMS`. The manifest lists the downloads uploaded by the project. GitHub's automatic Git source snapshots are outside that list.

## Establish the key

Get the [release public key](arven-release.pub). Before trusting it, compare its SHA-256 fingerprint against a copy you trust independently. A key, signature and fingerprint from a single location cannot establish that location's identity on their own.

~~~text
SHA256:0iUZXlsiFnP3Av8/N/h9sGV7VeMeZcq1qv7JeVZdV6Q
~~~

## Verify a download

Use an empty directory and a recent OpenSSH with `ssh-keygen -Y`. Save `arven-release.pub`, `SHA256SUMS`, `SHA256SUMS.sig` and the desired file there. Check the key first.

~~~sh
ssh-keygen -E sha256 -lf arven-release.pub
~~~

After confirming the fingerprint, verify the manifest. Stop on any error.

~~~sh
printf 'arven-releases %s\n' "$(cat arven-release.pub)" > allowed_signers
ssh-keygen -Y verify -f allowed_signers -I arven-releases -n arven-release \
  -s SHA256SUMS.sig < SHA256SUMS
~~~

Verify the **specific file you plan to use**. This example uses the QEMU kit. For the ISO change the final `.tar.gz` to `.iso`.

~~~sh
file=Arven-Linux-0.1.0-alpha.1-x86_64.tar.gz
awk -v name="$file" '$2 == name { print }' SHA256SUMS | sha256sum --check --strict -
~~~

Expect the exact filename followed by `OK`. If you downloaded all the files, use `sha256sum --check --strict SHA256SUMS`. The inner checksums in the QEMU kit cover its unpacked contents.

## Verify the Git tag

With Git supporting SSH signatures, from the checkout root check the fingerprint first, then derive an allowed signers file from the checked key.

~~~sh
ssh-keygen -E sha256 -lf release/arven-release.pub
signers=$(mktemp)
printf 'arven-releases %s\n' "$(cat release/arven-release.pub)" > "$signers"
git -c gpg.ssh.allowedSignersFile="$signers" verify-tag v0.1.0-alpha.1
rm -f "$signers"
git rev-parse 'v0.1.0-alpha.1^{commit}'
~~~

The tag uses the `git` namespace. The checksum manifest uses `arven-release`. Both identify `arven-releases` as the signer. This signing key is separate from the catalog keys used by arv.
