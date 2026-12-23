using System.IO;
using EdgeIconFusion.Core;

namespace EdgeIconFusion.Tests
{
    public class SettingsAndThemeTests
    {
        [Fact]
        public void SettingsStore_RoundTripsAndCreatesBackup()
        {
            string dir = TestImages.MakeTempDir("eif-settings");
            try
            {
                var s = new IconFusionSettings
                {
                    Theme = "dark",
                    LastSourcePath = @"C:\icons\a.png",
                    LastProfileDirectory = "Profile 1",
                    LastExportDirectory = @"C:\out",
                    UsePlate = false,
                    TrimTransparent = false,
                    BadgeScale = 0.65,
                    OverwriteProfilePicturePng = true,
                    PreviewBackdrop = "dark"
                };
                IconFusionSettingsStore.Save(s, dir);
                Assert.False(File.Exists(Path.Combine(dir, "settings.json.tmp")));
                IconFusionSettings loaded = IconFusionSettingsStore.Load(dir);
                Assert.Equal("dark", loaded.Theme);
                Assert.Equal(@"C:\icons\a.png", loaded.LastSourcePath);
                Assert.Equal("Profile 1", loaded.LastProfileDirectory);
                Assert.False(loaded.UsePlate);
                Assert.False(loaded.TrimTransparent);
                Assert.Equal(0.65, loaded.BadgeScale, 3);
                Assert.True(loaded.OverwriteProfilePicturePng);
                Assert.Equal("dark", loaded.PreviewBackdrop);
                Assert.Equal("checker", IconFusionSettingsStore.NormalizeBackdrop("invalid"));
                Assert.Equal("light", IconFusionSettingsStore.NormalizeBackdrop("LIGHT"));

                IconFusionSettingsStore.Save(loaded, dir);
                Assert.True(File.Exists(Path.Combine(dir, "settings.json.bak")));
            }
            finally
            {
                TestImages.SafeDelete(dir);
            }
        }

        [Fact]
        public void SettingsStore_CorruptFile_FallsBackToDefaultsAndClampsScale()
        {
            string dir = TestImages.MakeTempDir("eif-settings");
            try
            {
                File.WriteAllText(Path.Combine(dir, "settings.json"), "{not json");
                IconFusionSettings loaded = IconFusionSettingsStore.Load(dir);
                Assert.Equal("light", loaded.Theme);
                Assert.Equal(0.5, loaded.BadgeScale);
                Assert.True(loaded.UsePlate);

                Assert.Equal(0.25, IconFusionSettingsStore.NormalizeScale(0.1));
                Assert.Equal(0.75, IconFusionSettingsStore.NormalizeScale(0.99));
                Assert.Equal(0.5, IconFusionSettingsStore.NormalizeScale(double.NaN));
            }
            finally
            {
                TestImages.SafeDelete(dir);
            }
        }

        [Fact]
        public void Theme_HasLightAndDarkMapsWithDistinctValues()
        {
            Theme light = Theme.Light();
            Theme dark = Theme.Dark();
            var lightMap = light.ToResourceMap();
            var darkMap = dark.ToResourceMap();
            Assert.Equal(lightMap.Count, darkMap.Count);
            foreach (string key in lightMap.Keys)
            {
                Assert.True(darkMap.ContainsKey(key), "missing key " + key);
            }
            Assert.NotEqual(lightMap["ThemeWindowBg"], darkMap["ThemeWindowBg"]);
        }
    }
}
