// SPDX-License-Identifier: GPL-2.0-only
import java.io.*;
import java.nio.file.*;
import java.util.zip.InflaterInputStream;

/**
 * Rebuilds a patched payload from this phone's own stock file and a SHZDIFF1 delta
 * (see tools/shizuka/delta.py). Release ZIPs ship deltas so they carry no stock binaries.
 * The caller verifies the stock input and the output against their exact SHA-256 values.
 */
public final class PayloadPatch {
    private static final long MAX = 512L * 1024 * 1024;
    private PayloadPatch() {}

    static byte[] apply(byte[] old, InputStream deltaStream) throws IOException {
        DataInputStream header = new DataInputStream(deltaStream);
        byte[] magic = new byte[8];
        header.readFully(magic);
        if (!"SHZDIFF1".equals(new String(magic, "US-ASCII"))) throw new IOException("Not a SHZDIFF1 delta");
        long oldSize = header.readLong(), newSize = header.readLong();
        if (oldSize != old.length) throw new IOException("Stock file size differs from the delta's base");
        if (newSize < 0 || newSize > MAX) throw new IOException("Invalid output size");
        DataInputStream body = new DataInputStream(new BufferedInputStream(new InflaterInputStream(deltaStream), 65536));
        int count = body.readInt();
        if (count < 0 || count > 50_000_000) throw new IOException("Invalid control count");
        long[] controls = new long[count * 3];
        for (int i = 0; i < controls.length; i++) controls[i] = body.readLong();
        byte[] diff = block(body), extra = block(body);
        byte[] out = new byte[(int)newSize];
        long oldPos = 0; int newPos = 0, diffPos = 0, extraPos = 0;
        for (int i = 0; i < count; i++) {
            long x = controls[3 * i], y = controls[3 * i + 1], z = controls[3 * i + 2];
            if (x < 0 || y < 0 || oldPos < 0 || oldPos + x > old.length || newPos + x + y > out.length
                || diffPos + x > diff.length || extraPos + y > extra.length) throw new IOException("Corrupt delta control");
            for (int j = 0; j < x; j++) out[newPos + j] = (byte)(old[(int)oldPos + j] + diff[diffPos + j]);
            newPos += (int)x; diffPos += (int)x;
            System.arraycopy(extra, extraPos, out, newPos, (int)y);
            newPos += (int)y; extraPos += (int)y;
            oldPos += x + z;
        }
        if (newPos != out.length) throw new IOException("Delta output size mismatch");
        return out;
    }
    private static byte[] block(DataInputStream body) throws IOException {
        long length = body.readLong();
        if (length < 0 || length > MAX) throw new IOException("Invalid delta block");
        byte[] value = new byte[(int)length];
        body.readFully(value);
        return value;
    }
    public static void main(String[] args) {
        try {
            if (args.length != 3) throw new IllegalArgumentException("usage: PayloadPatch STOCK DELTA OUTPUT");
            byte[] old = Files.readAllBytes(Paths.get(args[0]));
            byte[] result;
            try (InputStream delta = new BufferedInputStream(new FileInputStream(args[1]))) { result = apply(old, delta); }
            Path output = Paths.get(args[2]), temp = Paths.get(args[2] + ".tmp");
            Files.write(temp, result);
            Files.move(temp, output, StandardCopyOption.REPLACE_EXISTING);
            System.out.println("payload_patch=ok bytes=" + result.length);
        } catch (Exception error) {
            System.err.println("payload_patch_error=" + error.getMessage());
            System.exit(1);
        }
    }
}
