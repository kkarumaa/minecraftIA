import java.io.File;
import java.nio.file.Path;
import net.minecraftforge.srgutils.IMappingFile;

/** Compose the two 1.20.1 mapping files already installed by the FTB launcher. */
class ComposeMappings {
    public static void main(String[] args) throws Exception {
        var officialToObfuscated = IMappingFile.load(new File(args[0]));
        var obfuscatedToSrg = IMappingFile.load(new File(args[1]));
        officialToObfuscated.chain(obfuscatedToSrg).write(Path.of(args[2]), IMappingFile.Format.TSRG2, false);
    }
}
