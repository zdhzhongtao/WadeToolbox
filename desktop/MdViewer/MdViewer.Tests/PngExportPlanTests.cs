using System.Linq;
using MdViewer.Core;

namespace MdViewer.Tests
{
    public class PngExportPlanTests
    {
        [Fact]
        public void 普通长度文档保持单次整页截图不缩放()
        {
            var plan = PngExportPlan.Compute(880, 5000, mobile: false);

            Assert.False(plan.Sliced);
            Assert.Single(plan.Slices);
            Assert.Equal(1.0, plan.Scale, 3);
            Assert.Equal(5000, plan.PixelHeight);
            Assert.Equal(0, plan.Slices[0].Y);
            Assert.Equal(5000, plan.Slices[0].Height, 3);
        }

        [Fact]
        public void 超过12000px的文档改为按Y轴分片且保持1x清晰度()
        {
            var plan = PngExportPlan.Compute(880, 20000, mobile: false);

            Assert.True(plan.Sliced);
            Assert.Equal(1.0, plan.Scale, 3);
            Assert.Equal(20000, plan.PixelHeight);
            Assert.Equal(3, plan.Slices.Count);
            Assert.All(plan.Slices, s => Assert.True(s.Height <= PngExportPlan.SliceMaxHeight + 0.001));
            Assert.Equal(20000, plan.Slices.Sum(s => s.Height), 3);
            Assert.Equal(0, plan.Slices[0].Y);
            Assert.Equal(8000, plan.Slices[1].Y, 3);
            Assert.Equal(16000, plan.Slices[2].Y, 3);
            Assert.Equal(4000, plan.Slices[2].Height, 3);
        }

        [Fact]
        public void 手机版式固定420宽且按2x高清输出()
        {
            var plan = PngExportPlan.Compute(420, 5000, mobile: true);

            Assert.True(plan.Mobile);
            Assert.False(plan.Sliced);
            Assert.Equal(2.0, plan.Scale, 3);
            Assert.Equal(840, plan.PixelWidth);
            Assert.Equal(10000, plan.PixelHeight);
        }

        [Fact]
        public void 手机版式超长文档分片且单片设备高度不超过截图上限()
        {
            var plan = PngExportPlan.Compute(420, 10000, mobile: true);

            Assert.True(plan.Sliced);
            Assert.Equal(2.0, plan.Scale, 3);
            Assert.Equal(2, plan.Slices.Count);
            Assert.All(plan.Slices, s => Assert.True(s.Height * plan.Scale <= PngExportPlan.SingleMaxSide + 0.001));
            Assert.Equal(20000, plan.PixelHeight);
        }

        [Fact]
        public void 超长文档按输出高度上限自动降倍且不报错()
        {
            var plan = PngExportPlan.Compute(420, 20000, mobile: true);

            Assert.True(plan.Sliced);
            Assert.Equal(PngExportPlan.MaxOutputHeight, plan.PixelHeight);
            Assert.True(plan.Scale < 2.0 && plan.Scale >= PngExportPlan.MinScale);
            Assert.All(plan.Slices, s => Assert.True(s.Height * plan.Scale <= PngExportPlan.SingleMaxSide + 0.001));
            Assert.Equal(20000, plan.Slices.Sum(s => s.Height), 3);
        }

        [Fact]
        public void 极端超长文档不会算出零缩放或超限像素()
        {
            var plan = PngExportPlan.Compute(880, 200000, mobile: false);

            Assert.True(plan.Sliced);
            Assert.True(plan.Scale >= PngExportPlan.MinScale);
            Assert.True(plan.PixelHeight <= PngExportPlan.MaxOutputHeight);
            Assert.True(plan.Slices.Count > 0);
            Assert.All(plan.Slices, s => Assert.True(s.Height * plan.Scale <= PngExportPlan.SingleMaxSide + 0.001));
            Assert.Equal(200000, plan.Slices.Sum(s => s.Height), 3);
        }

        [Fact]
        public void 宽高边界会被收进安全范围()
        {
            var narrow = PngExportPlan.Compute(10, 10, mobile: false);
            Assert.Equal(320, narrow.Width, 3);
            Assert.Equal(200, narrow.Height, 3);

            var huge = PngExportPlan.Compute(99999, 5000, mobile: false);
            Assert.Equal(8000, huge.Width, 3);
        }
    }
}
