"""Перевірка наявної leaf/chain пари; не CA, ACME або автоматичний reload."""
from datetime import datetime, timezone
import json
import os
from uuid import UUID, uuid4
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa,ec,ed25519,ed448
from .files import read_file, write_file, directory, encoded, OperationError


def inspect_pair(cert_path, key_path, *, require_valid=False):
    try:
        certs = x509.load_pem_x509_certificates(read_file(cert_path,65536))
        if not 1<=len(certs)<=5:
            raise ValueError()
        cert=certs[0]
        key=serialization.load_pem_private_key(read_file(key_path,65536),password=None)
        def public(value):
            return value.public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
        matches=public(cert.public_key())==public(key.public_key())
        strong=(isinstance(key,rsa.RSAPrivateKey) and key.key_size>=2048 or
                isinstance(key,ec.EllipticCurvePrivateKey) and key.key_size>=256 or
                isinstance(key,(ed25519.Ed25519PrivateKey,ed448.Ed448PrivateKey)))
        signature_hash=cert.signature_hash_algorithm
        strong=strong and (signature_hash is None or signature_hash.name not in {'md5','sha1'})
        now=datetime.now(timezone.utc)
        valid=cert.not_valid_before_utc<=now<cert.not_valid_after_utc
        if not matches or require_valid and not valid:
            raise OperationError('TLS_KEY_MISMATCH' if not matches else 'TLS_NOT_VALID_NOW')
        if require_valid and not strong:
            raise OperationError('TLS_WEAK_PAIR')
        return dict(subject=cert.subject.rfc4514_string(),issuer=cert.issuer.rfc4514_string(),
            not_before=cert.not_valid_before_utc.isoformat(),not_after=cert.not_valid_after_utc.isoformat(),
            sha256=cert.fingerprint(hashes.SHA256()).hex(),key_matches=matches,valid_now=valid,strong_key=bool(strong),chain_length=len(certs))
    except OperationError:
        raise
    except Exception:
        raise OperationError('TLS_INVALID_PAIR') from None


def install_pair(config, cert_path, key_path, *, confirmation):
    metadata=inspect_pair(cert_path,key_path,require_valid=True)
    if confirmation!='INSTALL:'+metadata['sha256']:
        raise OperationError('TLS_CONFIRMATION_REQUIRED')
    root=config.folder('tls')
    uid=uuid4()
    target=directory(root/str(uid))
    write_file(target/'cert.pem',read_file(cert_path,65536))
    write_file(target/'key.pem',read_file(key_path,65536))
    inspect_pair(target/'cert.pem',target/'key.pem',require_valid=True)
    temporary=root/(uid.hex+'.json')
    write_file(temporary,encoded({'id':str(uid)}))
    os.replace(temporary,root/'current.json')
    return dict(certificate_id=str(uid),**metadata,restart_required=True)


def current_metadata(config):
    root=config.folder('tls')
    if not (root/'current.json').exists():
        return {'installed':False}
    try:
        pointer=json.loads(read_file(root/'current.json',256))
        uid=UUID(pointer['id'])
        return dict(installed=True,certificate_id=str(uid),**inspect_pair(root/str(uid)/'cert.pem',root/str(uid)/'key.pem'))
    except OperationError:
        raise
    except Exception:
        raise OperationError('TLS_METADATA_INVALID') from None
