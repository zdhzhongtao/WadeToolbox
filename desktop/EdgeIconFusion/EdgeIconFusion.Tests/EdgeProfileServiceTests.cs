using System;
using System.IO;
using System.Text;
using EdgeIconFusion.Core;

namespace EdgeIconFusion.Tests
{
    public class EdgeProfileServiceTests
    {
        private const string LocalStateJson = @"{
  ""profile"": {
    ""info_cache"": {
      ""Default"": { ""name"": ""PersonalWork"" },
      ""Profile 1"": { ""name"": ""Miele"" },
      ""../evil"": { ""name"": ""Bad"" }
    }
  }
}";

        [Fact]
        public void ReadProfiles_ParsesInfoCacheFiltersUnsafeAndReportsIconExistence()
        {
            string dir = TestImages.MakeTempDir("eif-profiles");
            try
            {
                File.WriteAllText(Path.Combine(dir, "Local State"), LocalStateJson, Encoding.UTF8);
                Directory.CreateDirectory(Path.Combine(dir, "Default"));
                Directory.CreateDirectory(Path.Combine(dir, "Profile 1"));
                File.WriteAllBytes(Path.Combine(dir, "Default", "Edge Profile.ico"), new byte[] { 1, 2, 3 });

                var profiles = EdgeProfileService.ReadProfiles(out string warning, dir);

                Assert.Equal(string.Empty, warning);
                Assert.Equal(2, profiles.Count);
                Assert.Equal("Default", profiles[0].DirectoryName);
                Assert.Equal("Default · PersonalWork", profiles[0].DisplayText);
                Assert.True(profiles[0].IconExists);
                Assert.Equal("Profile 1", profiles[1].DirectoryName);
                Assert.Equal("Profile 1 · Miele", profiles[1].DisplayText);
                Assert.False(profiles[1].IconExists);
            }
            finally
            {
                TestImages.SafeDelete(dir);
            }
        }

        [Fact]
        public void ReadProfiles_MissingLocalState_ReturnsEmptyWithWarning()
        {
            string dir = TestImages.MakeTempDir("eif-profiles");
            try
            {
                var profiles = EdgeProfileService.ReadProfiles(out string warning, dir);
                Assert.Empty(profiles);
                Assert.Contains("Local State", warning);
            }
            finally
            {
                TestImages.SafeDelete(dir);
            }
        }

        [Theory]
        [InlineData("Default", true)]
        [InlineData("Profile 1", true)]
        [InlineData("../evil", false)]
        [InlineData("a\\b", false)]
        [InlineData("a/b", false)]
        [InlineData("", false)]
        [InlineData("..", false)]
        [InlineData("Default.", false)]
        [InlineData("CON", false)]
        [InlineData("NUL", false)]
        [InlineData("COM1", false)]
        public void IsSafeProfileDirectoryName_Validates(string name, bool expected)
        {
            Assert.Equal(expected, EdgeProfileService.IsSafeProfileDirectoryName(name));
        }

        [Fact]
        public void ReadProfiles_SortsDefaultFirstAndProfileNumbersNaturally()
        {
            string dir = TestImages.MakeTempDir("eif-profiles-sort");
            try
            {
                string json = @"{
  ""profile"": {
    ""info_cache"": {
      ""Profile 10"": { ""name"": ""Ten"" },
      ""Profile 2"": { ""name"": ""Two"" },
      ""Work"": { ""name"": ""Work"" },
      ""Default"": { ""name"": ""Main"" },
      ""Profile 1"": { ""name"": ""One"" }
    }
  }
}";
                File.WriteAllText(Path.Combine(dir, "Local State"), json, Encoding.UTF8);
                var profiles = EdgeProfileService.ReadProfiles(out string warning, dir);
                Assert.Equal(string.Empty, warning);
                Assert.Equal(
                    new[] { "Default", "Profile 1", "Profile 2", "Profile 10", "Work" },
                    System.Linq.Enumerable.ToArray(System.Linq.Enumerable.Select(profiles, p => p.DirectoryName)));
            }
            finally
            {
                TestImages.SafeDelete(dir);
            }
        }

        [Fact]
        public void ReadProfiles_WorksWhenLocalStateIsOpenForWriteByAnotherProcess()
        {
            string dir = TestImages.MakeTempDir("eif-profiles-share");
            try
            {
                string localState = Path.Combine(dir, "Local State");
                File.WriteAllText(localState, LocalStateJson, Encoding.UTF8);
                using (var fs = new FileStream(localState, FileMode.Open, FileAccess.ReadWrite, FileShare.ReadWrite | FileShare.Delete))
                {
                    var profiles = EdgeProfileService.ReadProfiles(out string warning, dir);
                    Assert.Equal(string.Empty, warning);
                    Assert.Equal(2, profiles.Count);
                }
            }
            finally
            {
                TestImages.SafeDelete(dir);
            }
        }

        [Fact]
        public void ApplyToProfile_ReplacesIconBacksUpOriginalAndRestores()
        {
            string userData = TestImages.MakeTempDir("eif-userdata");
            string backupRoot = TestImages.MakeTempDir("eif-backups");
            try
            {
                string profileDir = Path.Combine(userData, "Default");
                Directory.CreateDirectory(profileDir);
                string target = Path.Combine(profileDir, EdgeProfileService.IconFileName);
                byte[] original = Encoding.UTF8.GetBytes("OLD-ICON-BYTES");
                File.WriteAllBytes(target, original);
                byte[] ico = TestImages.MakeIco((16, SkiaSharp.SKColors.Red), (48, SkiaSharp.SKColors.Blue));

                ApplyIconResult first = EdgeProfileService.ApplyToProfile(ico, userData, "Default", null, backupRoot, "20260101-000000");
                Assert.True(first.Success);
                Assert.True(first.OriginalExisted);
                Assert.Equal(ico, File.ReadAllBytes(target));
                Assert.True(File.Exists(first.OriginalBackupPath));
                Assert.Equal(original, File.ReadAllBytes(first.OriginalBackupPath));
                Assert.True(File.Exists(first.BackupPath));
                Assert.Equal(original, File.ReadAllBytes(first.BackupPath));

                byte[] ico2 = TestImages.MakeIco((32, SkiaSharp.SKColors.Green));
                ApplyIconResult second = EdgeProfileService.ApplyToProfile(ico2, userData, "Default", null, backupRoot, "20260101-000001");
                Assert.True(second.Success);
                Assert.Equal(ico2, File.ReadAllBytes(target));
                // 首次的 original 备份不能被第二次覆盖
                Assert.Equal(original, File.ReadAllBytes(first.OriginalBackupPath));
                Assert.Equal(2, EdgeProfileService.ListBackups("Default", backupRoot).Count);

                ApplyIconResult restored = EdgeProfileService.RestoreOriginal(userData, "Default", backupRoot);
                Assert.True(restored.Success);
                Assert.Equal(original, File.ReadAllBytes(target));
                Assert.True(EdgeProfileService.HasOriginalBackup("Default", backupRoot));
            }
            finally
            {
                TestImages.SafeDelete(userData);
                TestImages.SafeDelete(backupRoot);
            }
        }

        [Fact]
        public void ApplyToProfile_RejectsInvalidIcoAndMissingProfileDir()
        {
            string userData = TestImages.MakeTempDir("eif-userdata");
            try
            {
                Directory.CreateDirectory(Path.Combine(userData, "Default"));
                Assert.Throws<IconFusionException>(() => EdgeProfileService.ApplyToProfile(new byte[] { 1, 2, 3 }, userData, "Default", null, userData));
                Assert.Throws<IconFusionException>(() => EdgeProfileService.ApplyToProfile(new byte[] { 0, 0, 1, 0, 1, 0 }, userData, "Missing", null, userData));
                Assert.Throws<IconFusionException>(() => EdgeProfileService.ApplyToProfile(new byte[] { 0, 0, 1, 0, 1, 0 }, userData, "../evil", null, userData));
            }
            finally
            {
                TestImages.SafeDelete(userData);
            }
        }

        [Fact]
        public void ApplyToProfile_OverwritesPictureWhenRequested_AndRestoresOriginalPicture()
        {
            string userData = TestImages.MakeTempDir("eif-userdata");
            string backupRoot = TestImages.MakeTempDir("eif-backups");
            try
            {
                string profileDir = Path.Combine(userData, "Default");
                Directory.CreateDirectory(profileDir);
                string iconPath = Path.Combine(profileDir, EdgeProfileService.IconFileName);
                string picturePath = Path.Combine(profileDir, EdgeProfileService.PictureFileName);
                byte[] origIcon = Encoding.UTF8.GetBytes("OLD-ICON");
                byte[] origPic = Encoding.UTF8.GetBytes("OLD-PICTURE");
                File.WriteAllBytes(iconPath, origIcon);
                File.WriteAllBytes(picturePath, origPic);

                byte[] ico = TestImages.MakeIco((48, SkiaSharp.SKColors.Red));
                byte[] png1 = TestImages.MakeSolidPng(64, SkiaSharp.SKColors.Blue);
                byte[] png2 = TestImages.MakeSolidPng(64, SkiaSharp.SKColors.Green);

                ApplyIconResult res1 = EdgeProfileService.ApplyToProfile(ico, userData, "Default", png1, backupRoot, "20260101-000000");
                Assert.True(res1.PictureRewritten);
                Assert.Equal(png1, File.ReadAllBytes(picturePath));
                Assert.True(File.Exists(res1.PictureBackupPath));

                // 第二次覆盖不得覆盖 original picture 备份
                ApplyIconResult res2 = EdgeProfileService.ApplyToProfile(ico, userData, "Default", png2, backupRoot, "20260101-000001");
                Assert.True(res2.PictureRewritten);
                Assert.Equal(png2, File.ReadAllBytes(picturePath));

                ApplyIconResult restored = EdgeProfileService.RestoreOriginal(userData, "Default", backupRoot);
                Assert.True(restored.Success);
                Assert.True(restored.PictureRewritten);
                Assert.Equal(origIcon, File.ReadAllBytes(iconPath));
                Assert.Equal(origPic, File.ReadAllBytes(picturePath));
            }
            finally
            {
                TestImages.SafeDelete(userData);
                TestImages.SafeDelete(backupRoot);
            }
        }

        [Fact]
        public void ApplyToProfile_WhenOriginalMissing_RestoreDeletesGeneratedIcon()
        {
            string userData = TestImages.MakeTempDir("eif-userdata");
            string backupRoot = TestImages.MakeTempDir("eif-backups");
            try
            {
                string profileDir = Path.Combine(userData, "Profile 2");
                Directory.CreateDirectory(profileDir);
                string target = Path.Combine(profileDir, EdgeProfileService.IconFileName);
                byte[] ico = TestImages.MakeIco((32, SkiaSharp.SKColors.Blue));

                ApplyIconResult applied = EdgeProfileService.ApplyToProfile(ico, userData, "Profile 2", null, backupRoot, "20260101-000000");
                Assert.True(applied.Success);
                Assert.False(applied.OriginalExisted);
                Assert.True(File.Exists(target));
                Assert.True(EdgeProfileService.HasOriginalBackup("Profile 2", backupRoot));

                ApplyIconResult restored = EdgeProfileService.RestoreOriginal(userData, "Profile 2", backupRoot);
                Assert.True(restored.Success);
                Assert.False(File.Exists(target));
                Assert.False(EdgeProfileService.HasOriginalBackup("Profile 2", backupRoot));
            }
            finally
            {
                TestImages.SafeDelete(userData);
                TestImages.SafeDelete(backupRoot);
            }
        }

        [Fact]
        public void RestoreOriginal_WithoutBackup_ReturnsFailure()
        {
            string userData = TestImages.MakeTempDir("eif-userdata");
            string backupRoot = TestImages.MakeTempDir("eif-backups");
            try
            {
                Directory.CreateDirectory(Path.Combine(userData, "Default"));
                ApplyIconResult res = EdgeProfileService.RestoreOriginal(userData, "Default", backupRoot);
                Assert.False(res.Success);
                Assert.Contains("没有找到", res.Message);
            }
            finally
            {
                TestImages.SafeDelete(userData);
                TestImages.SafeDelete(backupRoot);
            }
        }
    }
}
