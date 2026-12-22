const network = process.env.ALKEN_NETWORK_ORIGIN || 'https://alken.trydepth.xyz';

export default {
  ...(process.env.ALKEN_STANDALONE === '1' && { output: 'standalone' }),
  devIndicators: false,
  env: { ALKEN_NETWORK_ORIGIN: network },
  transpilePackages: ['@alken/ui'],
  async headers() {
    return [
      {
        source: '/coverage/earth.json',
        headers: [{ key: 'Cache-Control', value: 'public, max-age=86400' }],
      },
    ];
  },
  async rewrites() {
    return [
      { source: '/network/status.json', destination: network + '/status.json' },
      { source: '/dashboard/assets/:id', destination: '/dashboard/assets' },
      { source: '/dashboard/assets/:id/edit', destination: '/dashboard/assets' },
      { source: '/dashboard/schedules/:job', destination: '/dashboard/schedules' },
    ];
  },
  async redirects() {
    return [
      { source: '/solutions', destination: '/#solutions', permanent: false },
      { source: '/network/index.html', destination: '/network', permanent: false },
      { source: '/leaderboard', destination: '/network#leaderboard', permanent: false },
    ];
  },
};
