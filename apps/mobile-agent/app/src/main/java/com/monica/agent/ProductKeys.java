package com.monica.agent;
import android.security.keystore.*;
import java.security.*;
final class ProductKeys {
    static KeyStore store() throws Exception { KeyStore s=KeyStore.getInstance("AndroidKeyStore");s.load(null);return s; }
    static KeyPair create(String alias) throws Exception { KeyPairGenerator g=KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_RSA,"AndroidKeyStore");g.initialize(new KeyGenParameterSpec.Builder(alias,KeyProperties.PURPOSE_SIGN|KeyProperties.PURPOSE_VERIFY).setKeySize(3072).setDigests(KeyProperties.DIGEST_SHA256).setSignaturePaddings(KeyProperties.SIGNATURE_PADDING_RSA_PKCS1).setUserAuthenticationRequired(false).build());return g.generateKeyPair(); }
    static PrivateKey privateKey(String alias) throws Exception { return (PrivateKey)store().getKey(alias,null); }
    static PublicKey publicKey(String alias) throws Exception { return store().getCertificate(alias).getPublicKey(); }
    static void delete(String alias) throws Exception { if(alias!=null&&alias.startsWith("monica-product-"))store().deleteEntry(alias); }
}
