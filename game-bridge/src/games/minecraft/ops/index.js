'use strict';

/** op 类聚合：名称与元数据在 ../ops.js 的表里，这里只把各类导出成一张映射。 */

module.exports = {
  ...require('./queries'),
  ...require('./movement'),
  ...require('./blocks'),
  ...require('./fluids'),
  ...require('./farming'),
  ...require('./life'),
  ...require('./scripting'),
  ...require('./villagers'),
  ...require('./workstations'),
  ...require('./voxel'),
};