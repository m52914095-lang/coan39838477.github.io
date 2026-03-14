import base64
import hashlib

def xor_encrypt(data, key):
    """
    XOR encrypts data with key and returns base64 encoded string.
    """
    res = bytearray()
    for i in range(len(data)):
        res.append(ord(data[i]) ^ ord(key[i % len(key)]))
    return base64.b64encode(res).decode('utf-8')

def xor_decrypt(encoded_data, key):
    """
    Base64 decodes and XOR decrypts data with key.
    """
    data = base64.b64decode(encoded_data)
    res = bytearray()
    for i in range(len(data)):
        res.append(data[i] ^ ord(key[i % len(key)]))
    return res.decode('utf-8')

def hash_password(password, key="ConanEncryptKey2024"):
    """
    Hashes password using SHA-256 and then XOR encrypts it.
    This is based on the user's requirement for ENCRYPTED_PASS_HASH.
    """
    sha256_hash = hashlib.sha256(password.encode()).hexdigest()
    return xor_encrypt(sha256_hash, key)

if __name__ == "__main__":
    # Test XOR
    key = "DetectiveConan2024"
    url = "https://doodstream.com/e/abc123xyz"
    enc = xor_encrypt(url, key)
    dec = xor_decrypt(enc, key)
    print(f"URL: {url}")
    print(f"Encrypted: {enc}")
    print(f"Decrypted: {dec}")
    assert url == dec
    
    # Test Password Hash
    pass_key = "ConanEncryptKey2024"
    password = "test_password"
    hashed = hash_password(password, pass_key)
    print(f"Password: {password}")
    print(f"Hashed: {hashed}")
